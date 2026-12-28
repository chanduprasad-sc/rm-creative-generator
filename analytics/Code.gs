/* Bound to your PRIVATE Google Sheet. Only doPost is publicly deployed. */
const CREATIVE_FIELDS = ['rm_name', 'branch', 'bm', 'ch', 'sh', 'rh', 'zh', 'am', 'zm',
  'total_runs', 'total_fees', 'reward_points', 'ftd_runs', 'ftd_subscription'];
const HEADERS = ['event_id', 'timestamp', 'session_id', 'operator', 'action', 'broker',
  'status', 'images', 'captions', 'error_code', 'duration_ms', 'received_at',
  'output_mode', 'input_tokens', 'output_tokens', 'total_tokens', 'estimated_cost_inr', 'slack_channel_id',
  ...CREATIVE_FIELDS, 'source', 'failure_reason', 'creative_outcome', 'quality_feedback', 'feedback_at'];
const FAILURE_REASONS = {
  no_output: 'No output selected', missing_photo: 'Missing RM photo',
  missing_details: 'Missing RM details', photo_format: 'Unsupported photo format',
  photo_size: 'Photo was empty or too large', missing_runs: 'HDFC total runs missing',
  photo_download: 'Slack photo could not be downloaded or read',
  details_extraction: 'Could not extract creative details', image_generation: 'Image generation failed',
  slack_upload: 'Slack image upload failed', slack_caption: 'Slack caption post failed',
  unexpected: 'Unexpected generation error',
  validation: 'Input validation failed', generation_error: 'Generation failed (stage not recorded)',
  unexpected_error: 'Unexpected generation error',
  invalid_manual_details: 'Invalid manual details',
};
const OUTPUT_MODES = ['Image + caption', 'Image only', 'Caption only', 'No output selected'];
const CREATIVE_OUTCOMES = ['created', 'render_failed', 'blocked', 'not_requested'];
const FEEDBACK_COLUMN = HEADERS.indexOf('quality_feedback') + 1;
const QUALITY_TAB = 'CreativeQuality';
const SUMMARY_TAB = 'UsageSummary';

function ensureSummary_(ss) {
  let sheet = ss.getSheetByName(SUMMARY_TAB);
  if (!sheet) {
    sheet = ss.insertSheet(SUMMARY_TAB);
    sheet.getRange('A1:C1').setValues([['Date (IST)', 'Visits', 'Generated']]).setFontWeight('bold');
    sheet.getRange('E1:G1').setValues([['Month (IST)', 'Visits', 'Generated']]).setFontWeight('bold');
    sheet.getRange('I1:J1').setValues([['Visit event ID', 'Visit date (IST)']]);
    sheet.getRange('A:A').setNumberFormat('@');
    sheet.getRange('E:E').setNumberFormat('@');
    sheet.getRange('J:J').setNumberFormat('@');
    sheet.hideColumns(9, 2);
    sheet.setFrozenRows(1);
  }
  return sheet;
}

function usageDay_(timestamp) {
  return Utilities.formatDate(new Date(timestamp), 'Asia/Kolkata', 'yyyy-MM-dd');
}

function usageTimestampIst_(timestamp) {
  // Keep an explicit, parseable offset so reports don't depend on spreadsheet timezone.
  return Utilities.formatDate(new Date(timestamp), 'Asia/Kolkata', "yyyy-MM-dd'T'HH:mm:ss.SSSXXX");
}

function upgradeUsageSheetDisplay_(sheet, summary) {
  sheet.getRange('B:B').setNumberFormat('@');
  sheet.getRange('B1').setNote('Event time in India Standard Time (UTC+05:30).');
  const count = sheet.getLastRow() - 1;
  if (count > 0) {
    const range = sheet.getRange(2, 2, count, 1);
    const values = range.getValues();
    let changed = false;
    values.forEach(row => {
      const value = row[0];
      if (!(value instanceof Date) &&
          !(typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T.+(?:Z|[+-]\d{2}:\d{2})$/.test(value))) return;
      if (!Number.isFinite(new Date(value).getTime())) return;
      const converted = usageTimestampIst_(value);
      if (converted !== value) { row[0] = converted; changed = true; }
    });
    if (changed) range.setValues(values);
  }
  sheet.getRange('Q2:Q').setNumberFormat('"₹"#,##0.0000');
  summary.getRange('L1').setValue('Total estimated Claude cost').setFontWeight('bold');
  summary.getRange('L2').setFormula('=SUM(UsageEvents!Q2:Q)')
    .setNumberFormat('"₹"#,##0.0000')
    .setNote('All logged Claude cost estimates for Streamlit and Slack, including charged attempts that failed. Excludes unlogged costs, taxes, hosting and Cloudinary.');
  summary.setColumnWidth(12, 220);
}

function readUsageRows_(sheet) {
  const count = sheet.getLastRow() - 1;
  return count > 0 ? sheet.getRange(2, 1, count, HEADERS.length).getValues() : [];
}

function visitIndex_(summary) {
  const count = summary ? summary.getLastRow() - 1 : 0;
  return new Map(count > 0 ? summary.getRange(2, 9, count, 2).getValues().filter(r => r[0]) : []);
}

function countPeriods_(rows, visitIndex) {
  const days = new Map(), months = new Map();
  function add(day, visit, generated) {
    [[days, day], [months, day.slice(0, 7)]].forEach(([map, key]) => {
      const counts = map.get(key) || [key, 0, 0];
      counts[1] += visit;
      counts[2] += generated;
      map.set(key, counts);
    });
  }
  visitIndex.forEach(day => add(day, 1, 0));
  rows.forEach(r => {
    if (r[4] === 'generate') add(usageDay_(r[1]), 0, r[6] === 'success' ? 1 : 0);
    if (r[4] === 'visit' && !visitIndex.has(r[0])) add(usageDay_(r[1]), 1, 0);
  });
  const sorted = map => Array.from(map.values()).sort((a, b) => b[0].localeCompare(a[0]));
  return {daily: sorted(days), monthly: sorted(months)};
}

function ensureSummaryRows_(sheet, required) {
  const capacity = sheet.getMaxRows();
  if (required > capacity) sheet.insertRowsAfter(capacity, required - capacity);
}

function saveVisits_(summary, index, visits) {
  if (!visits.length) return;
  // Use the sheet's last row so this also works if summaries are longer than the ledger.
  const start = summary.getLastRow() + 1;
  ensureSummaryRows_(summary, start + visits.length - 1);
  summary.getRange(start, 9, visits.length, 2).setValues(visits);
  visits.forEach(([id, day]) => index.set(id, day));
}

function refreshUsageSummary_(summary, rows, index) {
  const periods = countPeriods_(rows, index);
  ensureSummaryRows_(summary, 1 + Math.max(periods.daily.length, periods.monthly.length));
  [[1, periods.daily], [5, periods.monthly]].forEach(([column, values]) => {
    const previous = summary.getRange(1, column).getDataRegion(SpreadsheetApp.Dimension.ROWS).getNumRows() - 1;
    if (values.length) summary.getRange(2, column, values.length, 3).setValues(values);
    if (previous > values.length) summary.getRange(2 + values.length, column, previous - values.length, 3).clearContent();
  });
}

function usageSource_(row) {
  if (row[32] === 'Creative app' || row[32] === 'Slack') return row[32];
  return row[17] || /^Slack [UW][A-Z0-9]+$/.test(String(row[3] || ''))
    ? 'Slack' : 'Creative app';
}

function failureLabel_(reason, code) {
  return [reason, code].map(key => Object.prototype.hasOwnProperty.call(FAILURE_REASONS, key)
    ? FAILURE_REASONS[key] : '').find(Boolean) || 'Failure reason not recorded';
}

function attemptStatus_(row) {
  // Classify known historical blockers in reports without rewriting raw logs.
  return row[6] === 'failure' && (row[34] === 'blocked' || row[9] === 'validation' ||
    ['Could not extract creative details', 'HDFC total runs missing',
      'Slack photo could not be downloaded or read'].includes(row[33]))
    ? 'blocked' : row[6];
}

function overviewRows_(rows, today) {
  const date = new Date(today + 'T00:00:00Z');
  const isoDay = value => value.toISOString().slice(0, 10);
  const monday = isoDay(new Date(date.getTime() - ((date.getUTCDay() + 6) % 7) * 86400000));
  const periods = [['Today', today], ['This week', monday], ['This month', today.slice(0, 7) + '-01']];
  const overview = periods.flatMap(([period, start]) =>
    ['Creative app', 'Slack'].map(source => [period, start, source, 0, 0, 0, 0, 0]));
  rows.forEach(row => {
    if (row[4] !== 'generate' || !Number.isFinite(new Date(row[1]).getTime())) return;
    const day = usageDay_(row[1]), source = usageSource_(row);
    overview.forEach(item => {
      if (day < item[1] || day > today || source !== item[2]) return;
      item[3] += Number(row[7]) || 0;
      item[4] += Number(row[8]) || 0;
      if (attemptStatus_(row) === 'failure') item[5]++;
      if (typeof row[16] === 'number' && Number.isFinite(row[16])) item[6] += row[16];
      else item[7]++;
    });
  });
  return overview;
}

function refreshUsageOverview_(summary, rows) {
  const today = usageDay_(new Date());
  summary.getRange('L5').setValue('Usage overview · through ' + today + ' IST').setFontWeight('bold');
  summary.getRange('L6:S6').setValues([['Period', 'From (IST)', 'Source', 'Images', 'Captions', 'Failed attempts',
    'Estimated Claude cost', 'Attempts without cost']]).setFontWeight('bold').setBackground('#F1F3F4');
  summary.getRange('M7:M12').setNumberFormat('@');
  summary.getRange('L7:S12').setValues(overviewRows_(rows, today));
  summary.getRange('R7:R12').setNumberFormat('"₹"#,##0.0000');
}

function refreshUsageOverview() {
  assertAdmin_();
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  const events = ss.getSheetByName('UsageEvents');
  if (!events) throw new Error('Run setupUsageTracking first.');
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    refreshUsageOverview_(ensureSummary_(ss), readUsageRows_(events));
    setupCreativeQuality_(ss);
  }
  finally { lock.releaseLock(); }
}

function setupCreativeQuality_(ss) {
  const sheet = ss.getSheetByName(QUALITY_TAB) || ss.insertSheet(QUALITY_TAB);
  sheet.getRange('A1').setValue('Creative quality by agent').setFontSize(18).setFontWeight('bold');
  sheet.getRange('A2').setValue('Quality success = Yes ÷ (Yes + No). Unrated images and pre-render blockers are excluded.');
  sheet.getRange('A3').setValue('This report covers Creative app images only. Agent names are self-reported; blank names are grouped as Unassigned.');
  sheet.getRange('A4').setValue('Render success = images created ÷ (images created + render failures). Older failures without a known stage are excluded.');
  sheet.getRange('A6:K6').setValues([['Agent', 'Image requests', 'Images created', 'Render failures',
    'Blocked before render', 'Unknown outcome', 'Yes', 'No', 'Unrated images',
    'Quality success rate', 'Render success rate']]).setFontWeight('bold').setBackground('#E5EEFF').setFontColor('#123463');
  sheet.getRange('A7').setValue('All agents');
  sheet.getRange('A7:K7').setFontWeight('bold').setBackground('#F0F5FF');
  sheet.getRange('B7:I7').setFormulas([Array.from('BCDEFGHI', col => '=SUM(' + col + '8:' + col + ')')]);
  sheet.getRange('J7:K7').setFormulas([['=IFERROR(G7/(G7+H7),"")', '=IFERROR(C7/(C7+D7),"")']]);
  sheet.getRange('A8').setFormula(
    '=IFNA(ARRAYFORMULA(LET(op,UsageEvents!D2:D,act,UsageEvents!E2:E,imgs,UsageEvents!H2:H,mode,UsageEvents!M2:M,' +
    'source,UsageEvents!AG2:AG,stage,UsageEvents!AH2:AH,code,UsageEvents!J2:J,' +
    'outcome,UsageEvents!AI2:AI,vote,UsageEvents!AJ2:AJ,' +
    'isimage,((imgs=1)+(mode="Image only")+(mode="Image + caption")+(outcome="created")+(outcome="blocked")+(outcome="render_failed"))>0,' +
    'made,imgs=1,renderbad,((outcome="render_failed")+((outcome="")*(stage="Image generation failed")))>0,' +
    'blocked,((outcome="blocked")+((outcome="")*((code="validation")+(stage="Could not extract creative details")+' +
    '(stage="HDFC total runs missing"))))>0,' +
    'query(FILTER(HSTACK(IF(LEN(TRIM(op)),PROPER(TRIM(op)),"Unassigned"),N(isimage),N(made),N(renderbad),' +
    'N(blocked),N((made+renderbad+blocked)=0),N(made*(vote="Yes")),N(made*(vote="No")),N(made*(vote<>"Yes")*(vote<>"No"))),' +
    '(act="generate")*(source="Creative app")*isimage),' +
    '"select Col1,sum(Col2),sum(Col3),sum(Col4),sum(Col5),sum(Col6),sum(Col7),sum(Col8),sum(Col9) ' +
    'group by Col1 order by sum(Col3) desc,Col1 label Col1 \'\',sum(Col2) \'\',sum(Col3) \'\',sum(Col4) \'\',sum(Col5) \'\',sum(Col6) \'\',' +
    'sum(Col7) \'\',sum(Col8) \'\',sum(Col9) \'\'",0))),"")');
  sheet.getRange('J8:K8').setFormulas([[ '=ARRAYFORMULA(IFERROR(G8:G/(G8:G+H8:H),""))',
    '=ARRAYFORMULA(IFERROR(C8:C/(C8:C+D8:D),""))' ]]);
  sheet.getRange('J7:K').setNumberFormat('0.0%');
  sheet.setFrozenRows(6);
  sheet.setColumnWidth(1, 185);
  sheet.setColumnWidths(2, 10, 145);
  sheet.setColumnWidth(5, 165);
}

function setupUsageViews_(ss, sheet, summary) {
  const rows = readUsageRows_(sheet);
  if (rows.length) sheet.getRange(2, 33, rows.length, 2).setValues(rows.map(row =>
    [usageSource_(row), ['failure', 'blocked'].includes(row[6]) ? (row[33] || failureLabel_(null, row[9])) : '']));
  // Preserve any existing filter configuration and column groups.
  if (!sheet.getFilter()) sheet.getRange('A:AH').createFilter();
  if (Array.from({length: CREATIVE_FIELDS.length}, (_, i) => sheet.getColumnGroupDepth(19 + i)).every(depth => !depth)) {
    sheet.getRange('S:AF').shiftColumnGroupDepth(1);
    sheet.getColumnGroup(19, 1).collapse();
  }
  summary.getRange('L3').setValue('Attempts without a cost estimate').setFontWeight('bold');
  summary.getRange('M3').setFormula('=COUNTIFS(UsageEvents!E2:E,"generate",UsageEvents!Q2:Q,"")')
    .setNote('All logged generation attempts. A numeric zero is a known cost, not a missing estimate.');
  summary.setColumnWidths(13, 7, 145);
  summary.setColumnWidth(18, 165);
  summary.setColumnWidth(19, 165);
  refreshUsageOverview_(summary, rows);
  let failures = ss.getSheetByName('FailedAttempts');
  if (!failures) failures = ss.insertSheet('FailedAttempts');
  ensureSummaryRows_(failures, 1 + rows.filter(row => row[4] === 'generate' && row[6] === 'failure').length);
  failures.getRange('A1:E1').setValues([['Time (IST)', 'Source', 'Broker', 'Failure reason', 'Error code']])
    .setFontWeight('bold').setBackground('#F1F3F4');
  failures.getRange('A2').setFormula('=IFNA(SORT(FILTER(HSTACK(UsageEvents!B2:B,UsageEvents!AG2:AG,' +
    'UsageEvents!F2:F,UsageEvents!AH2:AH,UsageEvents!J2:J),UsageEvents!E2:E="generate",' +
    'UsageEvents!G2:G="failure",UsageEvents!AI2:AI<>"blocked",UsageEvents!J2:J<>"validation",' +
    'UsageEvents!AH2:AH<>"Could not extract creative details",UsageEvents!AH2:AH<>"HDFC total runs missing",' +
    'UsageEvents!AH2:AH<>"Slack photo could not be downloaded or read"),1,FALSE),"")');
  failures.setFrozenRows(1);
  failures.setColumnWidth(1, 225);
  failures.setColumnWidth(4, 315);
  failures.setColumnWidth(5, 150);
}

function ensureUsageHeaders_(sheet) {
  if (sheet.getMaxColumns() < HEADERS.length) {
    sheet.insertColumnsAfter(sheet.getMaxColumns(), HEADERS.length - sheet.getMaxColumns());
  }
  if (sheet.getLastRow() === 0) sheet.appendRow(HEADERS);
  else if (sheet.getRange(1, 13).getValue() !== HEADERS[12] ||
           sheet.getRange(1, HEADERS.length).getValue() !== HEADERS[HEADERS.length - 1]) {
    sheet.getRange(1, 13, 1, HEADERS.length - 12).setValues([HEADERS.slice(12)]).setFontWeight('bold');
  }
}

function setupUsageTracking() {
  const p = PropertiesService.getScriptProperties();
  const ss = SpreadsheetApp.getActiveSpreadsheet();
  p.setProperty('SPREADSHEET_ID', ss.getId());
  if (!p.getProperty('ADMIN_EMAILS'))
    p.setProperty('ADMIN_EMAILS', Session.getEffectiveUser().getEmail());
  if (!p.getProperty('INGEST_SECRET'))
    p.setProperty('INGEST_SECRET', Utilities.getUuid() + Utilities.getUuid());
  let sheet = ss.getSheetByName('UsageEvents');
  if (!sheet) sheet = ss.insertSheet('UsageEvents');
  ensureUsageHeaders_(sheet);
  sheet.setFrozenRows(1);
  sheet.getRange(1, 1, 1, HEADERS.length).setFontWeight('bold');
  applyUsageStatusColors_(sheet);
  const summary = ensureSummary_(ss);
  upgradeUsageSheetDisplay_(sheet, summary);
  setupUsageViews_(ss, sheet, summary);
  setupCreativeQuality_(ss);
  refreshUsageSummary_(summary, readUsageRows_(sheet), visitIndex_(summary));
  onOpen();
}

function formatUsageStatuses() {
  assertAdmin_();
  const sheet = SpreadsheetApp.getActiveSpreadsheet().getSheetByName('UsageEvents');
  if (!sheet) throw new Error('UsageEvents not found. Run setupUsageTracking first.');
  applyUsageStatusColors_(sheet);
}

function applyUsageStatusColors_(sheet) {
  const styles = [
    {range: 'G2:G', formula: '=$G2="failure"', background: '#FCE8E6', foreground: '#8C1D18'},
    {range: 'J2:J', formula: '=$J2<>""', background: '#FFF4D1', foreground: '#694D00'},
    {range: 'G2:G', formula: '=$G2="success"', background: '#E6F4EA', foreground: '#146C2E'},
    {range: 'G2:G', formula: '=$G2="blocked"', background: '#FFF4D1', foreground: '#694D00'},
  ];
  const managed = styles.map(style => SpreadsheetApp.newConditionalFormatRule()
    .whenFormulaSatisfied(style.formula).setBackground(style.background)
    .setFontColor(style.foreground).setBold(true).setRanges([sheet.getRange(style.range)]).build());
  const others = sheet.getConditionalFormatRules().filter(rule => {
    const condition = rule.getBooleanCondition();
    const ranges = rule.getRanges();
    return !condition || condition.getCriteriaType() !== SpreadsheetApp.BooleanCriteria.CUSTOM_FORMULA ||
      ranges.length !== 1 || !styles.some(style => ranges[0].getA1Notation() === style.range &&
        condition.getCriteriaValues()[0] === style.formula);
  });
  sheet.setConditionalFormatRules(managed.concat(others));
}

function migrateLegacyVisits() {
  assertAdmin_();
  const lock = LockService.getScriptLock();
  lock.waitLock(10000);
  try {
    const ss = SpreadsheetApp.openById(PropertiesService.getScriptProperties().getProperty('SPREADSHEET_ID'));
    const sheet = ss.getSheetByName('UsageEvents');
    const rows = readUsageRows_(sheet);
    const summary = ensureSummary_(ss);
    const index = visitIndex_(summary);
    const copiedIds = new Set(index.keys());
    const visits = [];
    rows.forEach(r => {
      if (r[4] !== 'visit' || copiedIds.has(r[0])) return;
      visits.push([r[0], usageDay_(r[1])]);
      copiedIds.add(r[0]);
    });
    saveVisits_(summary, index, visits);
    refreshUsageSummary_(summary, rows, index);
    // Commit the visit counts before deleting any legacy rows.
    SpreadsheetApp.flush();
    for (let end = rows.length - 1; end >= 0;) {
      if (rows[end][4] !== 'visit') { end--; continue; }
      let start = end;
      while (start > 0 && rows[start - 1][4] === 'visit') start--;
      sheet.deleteRows(start + 2, end - start + 1);
      end = start - 1;
    }
    SpreadsheetApp.flush();
  } finally {
    lock.releaseLock();
  }
}

function onOpen() {
  SpreadsheetApp.getUi().createMenu('Usage Dashboard')
    .addItem('Open dashboard', 'openDashboard')
    .addItem('Refresh sheet overview', 'refreshUsageOverview').addToUi();
}

function assertAdmin_() {
  const email = Session.getActiveUser().getEmail().toLowerCase();
  const admins = (PropertiesService.getScriptProperties().getProperty('ADMIN_EMAILS') || '')
    .split(',').map(x => x.trim().toLowerCase()).filter(Boolean);
  if (!email || !admins.includes(email)) throw new Error('Admin access denied. Open the private sheet using an allowed Google account.');
}

function openDashboard() {
  assertAdmin_();
  SpreadsheetApp.getUi().showModalDialog(HtmlService.createHtmlOutputFromFile('Dashboard')
    .setWidth(1100).setHeight(740), 'Creative Generator — Usage');
}

function json_(data) {
  return ContentService.createTextOutput(JSON.stringify(data)).setMimeType(ContentService.MimeType.JSON);
}

function doGet() { return json_({ok: true, message: 'Write-only usage endpoint. No reports available here.'}); }

function safeText_(value, max) {
  let s = String(value || '').replace(/[\u0000-\u001f]/g, ' ').slice(0, max);
  // Prevent spreadsheet formula injection, including leading whitespace.
  if (/^\s*[=+@-]/.test(s)) s = "'" + s;
  return s;
}

function creativeCells_(details) {
  return CREATIVE_FIELDS.map(field => {
    const value = details && details[field];
    if (field === 'total_runs' && Number.isSafeInteger(value) && value >= 0) return value;
    return typeof value === 'string' ? safeText_(Array.from(value).slice(0, 100).join(''), 200) : '';
  });
}

function validateEvent_(e) {
  if (!e || !/^[a-f0-9-]{36}$/i.test(e.event_id || '') ||
      !/^[a-f0-9-]{36}$/i.test(e.session_id || '') ||
      !['visit', 'generate', 'feedback'].includes(e.action) ||
      !['HDFC', 'SMC'].includes(e.broker) ||
      !['success', 'failure', 'blocked'].includes(e.status) ||
      ![0, 1].includes(e.images) || ![0, 1].includes(e.captions) ||
      !['', 'validation', 'generation_error', 'unexpected_error'].includes(e.error_code) ||
      !Number.isFinite(e.duration_ms) || e.duration_ms < 0 || e.duration_ms > 86400000 ||
      !Number.isFinite(Date.parse(e.timestamp))) throw new Error('Invalid event');
  if ((e.action !== 'generate' || e.status === 'blocked') && (e.images || e.captions))
    throw new Error('Invalid output counts');
  if (e.action === 'feedback' && (!/^[a-f0-9-]{36}$/i.test(e.generation_id || '') ||
      !['Yes', 'No'].includes(e.feedback))) throw new Error('Invalid feedback');
  if (e.creative_outcome != null && (e.action !== 'generate' || !CREATIVE_OUTCOMES.includes(e.creative_outcome) ||
      (e.creative_outcome === 'created') !== (e.images === 1))) throw new Error('Invalid creative outcome');
  if ((e.output_mode != null && !OUTPUT_MODES.includes(e.output_mode)) ||
      [e.input_tokens, e.output_tokens].some(n => n != null && (!Number.isSafeInteger(n) || n < 0)) ||
      (e.cost_inr != null && (!Number.isFinite(e.cost_inr) || e.cost_inr < 0)) ||
      (e.slack_channel_id != null && !/^[CGD][A-Z0-9]+$/.test(e.slack_channel_id)))
    throw new Error('Invalid usage metadata');
  return e;
}

function doPost(e) {
  const lock = LockService.getScriptLock();
  try {
    // Up to 50 queued events including bounded, JSON-escaped creative fields.
    if (!e || !e.postData || e.postData.contents.length > 1000000) return json_({ok: false});
    const payload = JSON.parse(e.postData.contents);
    const props = PropertiesService.getScriptProperties();
    const expected = props.getProperty('INGEST_SECRET');
    if (!expected || payload.secret !== expected) return json_({ok: false});
    if (!Array.isArray(payload.events) || !payload.events.length || payload.events.length > 50)
      return json_({ok: false});
    const events = payload.events.map(validateEvent_);
    lock.waitLock(10000);
    const ss = SpreadsheetApp.openById(props.getProperty('SPREADSHEET_ID'));
    const sheet = ss.getSheetByName('UsageEvents');
    ensureUsageHeaders_(sheet);
    const summary = ensureSummary_(ss);
    const visitIndex = visitIndex_(summary);
    const n = sheet.getLastRow();
    const previous = readUsageRows_(sheet);
    const ids = new Set(previous.map(r => r[0]));
    const received = Utilities.formatDate(new Date(), 'Asia/Kolkata', 'yyyy-MM-dd HH:mm:ss') + ' IST';
    const rows = [];
    const visits = [];
    const feedback = [];
    events.forEach(v => {
      if (ids.has(v.event_id) || visitIndex.has(v.event_id)) return;
      ids.add(v.event_id);
      if (v.action === 'visit') {
        visits.push([v.event_id, usageDay_(v.timestamp)]);
        return;
      }
      if (v.action === 'feedback') {
        feedback.push(v);
        return;
      }
      rows.push([v.event_id, usageTimestampIst_(v.timestamp), v.session_id,
        safeText_(v.operator, 80), v.action, v.broker, v.status, v.images, v.captions,
        v.error_code, Math.round(v.duration_ms), received, v.output_mode || '',
        v.input_tokens == null ? '' : v.input_tokens, v.output_tokens == null ? '' : v.output_tokens,
        v.input_tokens == null || v.output_tokens == null ? '' : v.input_tokens + v.output_tokens,
        v.cost_inr == null ? '' : v.cost_inr, v.slack_channel_id || '', ...creativeCells_(v.creative_details),
        v.slack_channel_id || (v.source !== 'app' && /^Slack [UW][A-Z0-9]+$/.test(String(v.operator || '')))
          ? 'Slack' : 'Creative app',
        ['failure', 'blocked'].includes(v.status) ? failureLabel_(v.failure_reason, v.error_code) : '', v.creative_outcome || '', '', '']);
    });
    saveVisits_(summary, visitIndex, visits);
    if (rows.length) {
      ensureSummaryRows_(sheet, n + rows.length);
      sheet.getRange(n + 1, 1, rows.length, HEADERS.length).setValues(rows);
    }
    const allRows = previous.concat(rows);
    const indexById = new Map(allRows.map((row, index) => [row[0], index]));
    const rejected = [];
    feedback.forEach(v => {
      const index = indexById.get(v.generation_id);
      const row = allRows[index];
      if (!row || row[4] !== 'generate' || row[7] !== 1 || row[2] !== v.session_id || row[5] !== v.broker ||
          usageSource_(row) !== 'Creative app') {
        rejected.push(v.event_id);
        return;
      }
      if (row[FEEDBACK_COLUMN - 1] && row[FEEDBACK_COLUMN - 1] !== v.feedback) {
        rejected.push(v.event_id);
        return;
      }
      if (row[FEEDBACK_COLUMN - 1]) return; // Same vote retried; never count twice.
      const timestamp = usageTimestampIst_(v.timestamp);
      sheet.getRange(index + 2, FEEDBACK_COLUMN, 1, 2).setValues([[v.feedback, timestamp]]);
      row[FEEDBACK_COLUMN - 1] = v.feedback;
    });
    if (rows.length || visits.length) {
      refreshUsageSummary_(summary, allRows, visitIndex);
      refreshUsageOverview_(summary, allRows);
    }
    const failures = ss.getSheetByName('FailedAttempts');
    if (failures && rows.some(row => row[6] === 'failure'))
      ensureSummaryRows_(failures, 1 + allRows.filter(row => row[4] === 'generate' && row[6] === 'failure').length);
    SpreadsheetApp.flush();
    return json_({ok: true, rejected});
  } catch (err) {
    return json_({ok: false}); // Do not expose sheet IDs, names, or secret values.
  } finally {
    if (lock.hasLock()) lock.releaseLock();
  }
}

function getDashboardData(start, end) {
  assertAdmin_();
  if (!/^\d{4}-\d{2}-\d{2}$/.test(start) || !/^\d{4}-\d{2}-\d{2}$/.test(end) || start > end)
    throw new Error('Choose a valid date range.');
  const props = PropertiesService.getScriptProperties();
  const ss = SpreadsheetApp.openById(props.getProperty('SPREADSHEET_ID'));
  return summarize_(readUsageRows_(ss.getSheetByName('UsageEvents')), start, end, visitIndex_(ss.getSheetByName(SUMMARY_TAB)));
}

function summarize_(rows, start, end, visitIndex = new Map()) {
  const totals = {visits: 0, ...emptyCounts_('All agents')};
  const days = {}, users = {}, brokers = {}, errors = {}, sessions = new Set(), names = new Set();
  const recent = [];
  visitIndex.forEach(day => { if (day >= start && day <= end) totals.visits++; });
  rows.forEach(r => {
    const day = usageDay_(r[1]);
    if (day < start || day > end) return;
    if (r[4] === 'visit') { if (!visitIndex.has(r[0])) totals.visits++; return; }
    if (r[4] !== 'generate') return;
    const status = attemptStatus_(r);
    sessions.add(r[2]);
    if (r[3]) names.add(String(r[3]).toLowerCase());
    recent.push({time: Utilities.formatDate(new Date(r[1]), 'Asia/Kolkata', 'yyyy-MM-dd HH:mm:ss'),
      user: String(r[3] || 'Anonymous ' + r[2].slice(0, 8)), broker: r[5], status,
      mode: r[12] || (r[7] && r[8] ? 'Image + caption' : r[7] ? 'Image only' : r[8] ? 'Caption only' : '—'),
      tokens: typeof r[15] === 'number' ? r[15] : null, cost: typeof r[16] === 'number' ? r[16] : null});
    const userKey = r[3] ? 'name:' + String(r[3]).toLowerCase() : 'session:' + r[2];
    if (!days[day]) days[day] = emptyCounts_(day);
    if (!users[userKey]) users[userKey] = emptyCounts_(r[3] || 'Anonymous ' + r[2].slice(0, 8));
    if (!brokers[r[5]]) brokers[r[5]] = emptyCounts_(r[5]);
    const groups = [totals, days[day], users[userKey], brokers[r[5]]];
    groups.forEach(g => {
      g.attempts++;
      if (status === 'success') g.successes++;
      else if (status === 'blocked') g.blocked++;
      else g.failures++;
      g.images += Number(r[7]) || 0;
      g.captions += Number(r[8]) || 0;
    });
    if (status === 'failure') errors[r[9] || 'unknown'] = (errors[r[9] || 'unknown'] || 0) + 1;
  });
  return {totals, sessions: sessions.size, namedOperators: names.size,
    days: Object.values(days).sort((a,b) => b.label.localeCompare(a.label)),
    users: Object.values(users).sort((a,b) => b.attempts - a.attempts),
    brokers: Object.values(brokers), errors,
    recent: recent.sort((a,b) => b.time.localeCompare(a.time)).slice(0, 100)};
}

function emptyCounts_(label) {
  return {label: label, attempts: 0, successes: 0, failures: 0, blocked: 0, images: 0, captions: 0};
}
