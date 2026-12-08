// Streamlit Components v2: runs in the page so mobile file sharing is not iframe-blocked.
export default function ({ parentElement, data }) {
  const button = parentElement.querySelector('#share-image');
  const copyImageButton = parentElement.querySelector('#copy-image');
  const status = parentElement.querySelector('[role=status]');
  const caption = data.caption || '';
  button.textContent = caption ? 'Share Image & Copy Caption' : 'Share Image';
  const bin = atob(data.png);
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  const file = new File([bytes], data.filename, {type: 'image/png'});
  const shareData = { files: [file] };
  let supported = false;
  try { supported = Boolean(navigator.share && navigator.canShare && navigator.canShare(shareData)); } catch (_) {}

  copyImageButton.onclick = async () => {
    if (!navigator.clipboard?.write || typeof ClipboardItem !== 'function') {
      status.textContent = 'This browser can’t copy images. Use Download PNG below.';
      return;
    }
    button.disabled = copyImageButton.disabled = true;
    status.textContent = 'Copying image…';
    try {
      await navigator.clipboard.write([new ClipboardItem({'image/png': file})]);
      status.textContent = 'Image copied. Paste it into WhatsApp, Slack, or another app.';
    } catch (_) {
      status.textContent = 'Couldn’t copy the image. Use Download PNG below.';
    } finally {
      button.disabled = copyImageButton.disabled = false;
    }
  };

  function copyCaption() {
    if (!caption) return Promise.resolve('');
    const field = document.createElement('textarea');
    field.value = caption;
    field.setAttribute('readonly', '');
    field.style.cssText = 'position:fixed;top:0;left:0;opacity:0;width:1px;height:1px';
    document.body.appendChild(field);
    field.select();
    field.setSelectionRange(0, caption.length);
    let copied = false;
    try { copied = document.execCommand('copy'); } catch (_) {}
    field.remove();
    if (copied) return Promise.resolve('Caption copied.');
    const fallback = 'Could not copy automatically. Use Copy caption below.';
    try {
      if (navigator.clipboard) return navigator.clipboard.writeText(caption).then(() => 'Caption copied.', () => fallback);
    } catch (_) {}
    return Promise.resolve(fallback);
  }

  button.onclick = async () => {
    button.disabled = copyImageButton.disabled = true;
    status.textContent = '';
    // Start both directly from the tap; awaiting clipboard first can lose activation.
    const copy = copyCaption();
    let message = 'Image sharing isn’t available here. Use Download PNG below.';
    if (supported) {
      try { await navigator.share(shareData); message = ''; }
      catch (err) {
        message = err.name === 'AbortError' ? 'Share cancelled.' : 'Couldn’t share here. Use Download PNG below.';
      }
    }
    status.textContent = [message, await copy].filter(Boolean).join(' ');
    button.disabled = copyImageButton.disabled = false;
  };
  status.textContent = caption ? 'Copies the caption so you can paste it in the receiving app.' : '';
  return () => { button.onclick = copyImageButton.onclick = null; };
}
