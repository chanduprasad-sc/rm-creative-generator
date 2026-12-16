export default function ({ parentElement, data, setTriggerValue }) {
  const field = parentElement.querySelector('textarea');
  const status = parentElement.querySelector('[role=status]');
  const box = parentElement.querySelector('.paste-box');
  let reader;
  function showStatus(message = '', reading = false) {
    status.textContent = message;
    box.dataset.reading = String(reading);
    field.setAttribute('aria-busy', String(reading));
  }
  showStatus();
  field.onpaste = (event) => {
    event.preventDefault();
    if (reader?.readyState === 1) return;
    const clipboard = event.clipboardData;
    const photo = Array.from(clipboard?.items ?? [])
      .find(item => item.kind === 'file' && item.type.startsWith('image/'))?.getAsFile()
      || Array.from(clipboard?.files ?? []).find(file => file.type.startsWith('image/'));
    if (!photo) {
      status.textContent = 'No image found. Copy the photo itself, or switch to Upload photo.';
      return;
    }
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(photo.type)) {
      status.textContent = 'Use a JPG, PNG, or WEBP photo.';
      return;
    }
    if (photo.size > data.maxBytes) {
      status.textContent = 'The photo must be 12 MB or smaller.';
      return;
    }
    reader = new FileReader();
    showStatus('Reading photo…', true);
    reader.onload = () => {
      const encoded = typeof reader.result === 'string' && reader.result.split(',', 2)[1];
      if (!encoded) {
        showStatus('Couldn’t read that photo. Try pasting again or upload the file.');
        return;
      }
      showStatus();
      setTriggerValue('photo', encoded);
    };
    reader.onerror = () => showStatus('Couldn’t read that photo. Try pasting again or upload the file.');
    reader.onabort = () => showStatus();
    reader.readAsDataURL(photo);
  };
  return () => {
    field.onpaste = null;
    if (reader?.readyState === 1) reader.abort();
  };
}
