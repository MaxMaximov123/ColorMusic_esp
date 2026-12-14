// One socket and one independent MSE timeline per quality.
export function openCameraPlayer(video, url, { ready, failed, detections, detectorState }) {
  const Source = window.ManagedMediaSource || window.MediaSource
  const socket = new WebSocket(url)
  socket.binaryType = 'arraybuffer'
  let closed = false, media, buffer, objectUrl, first = true
  let queue = []
  let appendingSeq = null
  const fragmentEnds = new Map(), pendingDetections = new Map()
  function remember(map, key, value) {
    map.set(key, value)
    if (map.size > 32) map.delete(map.keys().next().value)
  }
  function onDetection(msg) {
    if (!detections) return
    if (msg.seq == null) return detections(msg) // older relay
    if (!fragmentEnds.has(msg.seq)) return remember(pendingDetections, msg.seq, msg)
    // The detector samples the LAST frame of this exact fragment. Use the
    // browser's presentation timeline, even if MSE adjusted the original PTS.
    detections({ ...msg, pts: fragmentEnds.get(msg.seq) - 0.1 })
  }
  let watchdog
  const arm = () => {
    clearTimeout(watchdog)
    watchdog = setTimeout(() => fail('Камера не передаёт видео'), 20000)
  }
  function close() {
    if (closed) return
    closed = true
    clearTimeout(watchdog)
    socket.onclose = socket.onmessage = socket.onerror = null
    socket.close()
    video.removeEventListener('playing', playing)
    video.removeEventListener('error', decodeError)
    video.removeEventListener('timeupdate', arm)
    if (buffer) buffer.removeEventListener('updateend', appended)
    video.removeAttribute('src')
    video.load()
    if (objectUrl) URL.revokeObjectURL(objectUrl)
    queue = []
  }
  function fail(message) {
    if (closed) return
    close()
    failed(message)
  }
  function decodeError() { fail('Ошибка декодирования видео') }
  function playing() { if (!closed) ready() }
  function appended() {
    let sample
    if (appendingSeq !== null && buffer.buffered.length) {
      remember(fragmentEnds, appendingSeq, buffer.buffered.end(buffer.buffered.length - 1))
      sample = pendingDetections.get(appendingSeq)
      pendingDetections.delete(appendingSeq)
    }
    appendingSeq = null
    drain()
    if (sample) onDetection(sample)
  }
  function drain() {
    if (closed || !buffer || buffer.updating) return
    try {
      if (buffer.buffered.length) {
        const end = buffer.buffered.end(buffer.buffered.length - 1)
        const start = buffer.buffered.start(0)
        if (first || end - video.currentTime > 3) {
          video.currentTime = Math.max(buffer.buffered.start(buffer.buffered.length - 1), end - (first ? 0.1 : 0.5))
          first = false
        }
        if (video.paused) video.play().catch(() => {})
        if (end - start > 30) { buffer.remove(start, end - 10); return }
      }
      if (queue.length) {
        const packet = queue.shift()
        const view = new DataView(packet)
        if (detections && view.byteLength >= 24 && view.getUint32(4) === 0x6d6f6f66 &&
            view.getUint32(12) === 0x6d666864) appendingSeq = view.getUint32(20)
        buffer.appendBuffer(packet)
      }
    } catch { decodeError() }
  }
  video.addEventListener('playing', playing)
  video.addEventListener('error', decodeError)
  video.addEventListener('timeupdate', arm)
  arm()
  socket.onmessage = ({ data }) => {
    try {
      if (typeof data === 'string') {
        const msg = JSON.parse(data)
        if (msg.type === 'detections') {
          detectorState?.('result', msg)
          onDetection(msg)
        }
        if (msg.type === 'detectorState') detectorState?.(msg.state)
        if (msg.error || msg.status === 'reconnecting') fail(msg.error || 'Камера переподключается...')
      } else if (new Uint8Array(data)[0] === 6) {
        const mime = `video/mp4; codecs="${new TextDecoder().decode(data.slice(1))}"`
        if (!Source?.isTypeSupported(mime) || media) return fail('Неподдерживаемый формат видео')
        media = new Source()
        media.addEventListener('sourceopen', () => {
          if (closed || buffer) return
          try {
            buffer = media.addSourceBuffer(mime)
            buffer.addEventListener('updateend', appended)
            buffer.addEventListener('error', decodeError)
            drain()
          } catch { decodeError() }
        }, { once: true })
        video.disableRemotePlayback = true
        objectUrl = URL.createObjectURL(media)
        video.src = objectUrl
      } else {
        if (queue.length >= 64) return fail('Соединение не успевает за потоком')
        queue.push(data)
        drain()
      }
    } catch { decodeError() }
  }
  socket.onerror = socket.onclose = () => fail('Соединение с камерой прервано')
  return close
}
