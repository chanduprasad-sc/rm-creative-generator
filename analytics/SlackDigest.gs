/* Add to the private Usage Sheet's bound Apps Script project. */
function slackDigestConfig_() {
  const props = PropertiesService.getScriptProperties();
  const channel = props.getProperty('SLACK_DIGEST_CHANNEL_ID') || '';
  const webhook = props.getProperty('SLACK_DIGEST_WEBHOOK_URL') || '';
  const sheetId = props.getProperty('SPREADSHEET_ID');
  if (!sheetId || !/^[CG][A-Z0-9]+$/.test(channel) ||
      !/^https:\/\/hooks\.slack\.com\/services\/[A-Za-z0-9]+\/[A-Za-z0-9]+\/[A-Za-z0-9]+$/.test(webhook))
    throw new Error('Set SPREADSHEET_ID, SLACK_DIGEST_CHANNEL_ID and SLACK_DIGEST_WEBHOOK_URL in Script properties.');
  return {props, channel, webhook, sheetId};
}

function installSlackDigest() {
  assertAdmin_();
  slackDigestConfig_();
  const existing = ScriptApp.getProjectTriggers().filter(t => t.getHandlerFunction() === 'postSlackDigest_');
  ScriptApp.newTrigger('postSlackDigest_').timeBased().everyDays(1).atHour(9).inTimezone('Asia/Kolkata').create();
  existing.forEach(t => ScriptApp.deleteTrigger(t));
}

function digestPeriods_(today) {
  // Use UTC calendar arithmetic on an IST date string, not elapsed local hours.
  const day = new Date(today + 'T00:00:00Z');
  const iso = date => date.toISOString().slice(0, 10);
  const back = n => iso(new Date(day.getTime() - n * 86400000));
  const periods = [{key: 'daily', title: '📊 Daily Usage', start: back(1), end: today}];
  if (day.getUTCDay() === 1) periods.push({key: 'weekly', title: '📅 Weekly Recap', start: back(7), end: today});
  if (day.getUTCDate() === 1) {
    periods.push({key: 'monthly', title: '📈 Monthly Roundup', start: iso(new Date(Date.UTC(day.getUTCFullYear(), day.getUTCMonth() - 1, 1))), end: today});
    if (day.getUTCMonth() === 0)
      periods.push({key: 'yearly', title: '🏆 Year in Review', start: (day.getUTCFullYear() - 1) + '-01-01', end: today});
  }
  return periods;
}

function digestMessages_(rows, today, channel) {
  const periods = digestPeriods_(today);
  const brokers = ['HDFC', 'SMC'];
  const empty = () => ({images: 0, captions: 0});
  periods.forEach(p => {
    p.app = empty();
    p.slack = empty();
    p.unattributed = 0;
    p.brokers = Object.fromEntries(brokers.map(broker => [broker, {success: 0, failure: 0}]));
  });
  const first = periods.reduce((start, p) => p.start < start ? p.start : start, today);
  rows.forEach(r => {
    const status = r[6];
    if (r[4] !== 'generate' || (status !== 'success' && status !== 'failure')) return;
    const day = usageDay_(r[1]);
    if (day < first || day >= today) return;
    const slack = Boolean(r[17]) || /^Slack [UW][A-Z0-9]+$/.test(String(r[3] || ''));
    periods.forEach(p => {
      if (day < p.start || day >= p.end) return;
      if (slack && r[17] !== channel) {
        if (!r[17]) p.unattributed++;
        return;
      }
      if (brokers.includes(r[5])) p.brokers[r[5]][status]++;
      if (status !== 'success') return;
      const target = slack ? p.slack : p.app;
      if (Number(r[7]) === 1) target.images++;
      if (Number(r[8]) === 1) target.captions++;
    });
  });
  const line = (label, c) => '*' + label + ':* Images: ' + c.images + ', Captions: ' + c.captions;
  return periods.map(p => {
    const last = new Date(Date.parse(p.end + 'T00:00:00Z') - 86400000).toISOString().slice(0, 10);
    const range = p.start === last ? last : p.start + ' to ' + last;
    const text = '*' + p.title + ' · Creative Generator*\n' +
      '_' + range + ' (IST)_\n\n' +
      line('Creative app', p.app) +
      (p.slack.images || p.slack.captions ? '\n' + line('Slack channel', p.slack) : '') + '\n\n' +
      line('Total', {images: p.app.images + p.slack.images, captions: p.app.captions + p.slack.captions}) +
      '\n\n*By broker · generation attempts*\n' + brokers.map(broker =>
        '*' + broker + ':* Success: ' + p.brokers[broker].success +
        ', Failure: ' + p.brokers[broker].failure).join('\n') +
      (p.unattributed ? '\n\n_' + p.unattributed + ' older Slack attempt(s) excluded: channel not recorded._' : '');
    return {key: p.key, text};
  });
}

function postSlackDigest_() {
  const {props, channel, webhook, sheetId} = slackDigestConfig_();
  const today = usageDay_(new Date());
  const marker = 'SLACK_DIGEST_LAST_SENT_' + channel;
  // Separate this from the ingest script lock so posting does not delay generation logging.
  const lock = LockService.getUserLock();
  lock.waitLock(10000);
  try {
    // The old combined report already covered all due periods if it ran today.
    if (props.getProperty(marker) === today) return;
    const sheet = SpreadsheetApp.openById(sheetId).getSheetByName('UsageEvents');
    if (!sheet) throw new Error('UsageEvents sheet is missing.');
    const count = sheet.getLastRow() - 1;
    const rows = count > 0 ? sheet.getRange(2, 1, count, Math.min(sheet.getMaxColumns(), 18)).getValues() : [];
    const failed = [];
    let attempted = false;
    digestMessages_(rows, today, channel).forEach(({key, text}) => {
      const periodMarker = marker + '_' + key;
      if (props.getProperty(periodMarker) === today) return;
      // Stay below Slack's per-channel posting limit when periods overlap.
      if (attempted) Utilities.sleep(1100);
      attempted = true;
      let response;
      try {
        response = UrlFetchApp.fetch(webhook, {
          method: 'post', contentType: 'application/json',
          payload: JSON.stringify({text, unfurl_links: false, unfurl_media: false}),
          muteHttpExceptions: true, followRedirects: false,
        });
      } catch (_) {
        failed.push(key + ' (connection error)');
        return;
      }
      if (response.getResponseCode() !== 200 || response.getContentText().trim() !== 'ok') {
        failed.push(key + ' (HTTP ' + response.getResponseCode() + ')');
        return;
      }
      props.setProperty(periodMarker, today);
    });
    if (failed.length) throw new Error('Slack digest not delivered: ' + failed.join(', '));
  } finally {
    lock.releaseLock();
  }
}
