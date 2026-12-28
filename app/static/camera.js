// Webcam helpers shared by sign-up and the kiosk. Uploading a picture works when there is no camera.
const video = document.querySelector('video');
if (video) {
  navigator.mediaDevices?.getUserMedia({ video: { width: 640, height: 480 } })
    .then(s => { video.srcObject = s; video.play(); })
    .catch(() => { video.hidden = true; });
}
function snapshot() {
  if (!video || !video.videoWidth) return '';
  const c = document.createElement('canvas');
  c.width = video.videoWidth; c.height = video.videoHeight;
  c.getContext('2d').drawImage(video, 0, 0);
  return c.toDataURL('image/jpeg', 0.92);
}
function readFile(file) {
  return new Promise(done => { const r = new FileReader(); r.onload = () => done(r.result); r.readAsDataURL(file); });
}
const shots = document.querySelector('.shots');
if (shots) {
  const add = url => {
    if (!url || shots.children.length >= 5) return;
    const box = document.createElement('span');
    const img = Object.assign(document.createElement('img'), { src: url, alt: 'Face photo' });
    const hidden = Object.assign(document.createElement('input'), { type: 'hidden', name: 'photo', value: url });
    img.title = 'Click to remove'; img.onclick = () => box.remove();
    box.append(img, hidden); shots.append(box);
  };
  document.getElementById('take').onclick = () => add(snapshot());
  document.getElementById('upload').onchange = async e => { for (const f of e.target.files) add(await readFile(f)); };
}
