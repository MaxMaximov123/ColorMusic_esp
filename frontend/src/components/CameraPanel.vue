<script setup>
import { ref, onMounted, onUnmounted, computed, nextTick } from 'vue'
import { openCameraPlayer } from '../composables/openCameraPlayer.js'
import { useAuth } from '../composables/useAuth.js'

const { getToken } = useAuth()

const ipeyeLogin = ref('')
const ipeyePassword = ref('')
const ipeyeSession = ref(null)
const cameras = ref([])
const selectedCamera = ref(null)
const loginLoading = ref(false)
const loginError = ref('')
const streamStatus = ref('')
const streamError = ref('')
const isFullscreen = ref(false)
const fsFallback = ref(false)
const autoConnecting = ref(true)
const cameraMode = ref(null) // 'rtsp' | 'ipeye'

const videoRef = ref(null)
const viewportRef = ref(null)

const hdVideoRef = ref(null)
const showingHD = ref(false)
let disposeViewer = null
let unmounted = false
const boxes = ref([])
const detectorStatus = ref('')
const logsByCamera = ref({})
const detectionLog = computed(() => logsByCamera.value[selectedCamera.value] || [])
const logClock = new Intl.DateTimeFormat('ru-RU', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
let logId = 0

function logDetections(cameraId, { boxes, detectedAt }) {
  if (!boxes.length) return
  const time = logClock.format(detectedAt ?? Date.now())
  const entries = boxes.map(({ label, confidence }) => ({
    id: ++logId, time, label,
    probability: Number.isFinite(confidence) ? `${Math.round(confidence * 100)}%` : '—'
  }))
  logsByCamera.value[cameraId] = entries.concat(logsByCamera.value[cameraId] || []).slice(0, 100)
}
const frameAspect = ref(16 / 9)
let samples = [], detectionExpiry
let latestTimeless = null

function activeVideo() {
  return showingHD.value ? hdVideoRef.value : videoRef.value
}

function syncBoxes() {
  const video = activeVideo()
  if (latestTimeless) {
    if (Date.now() - latestTimeless.at < 5000) {
      if (video?.videoHeight) frameAspect.value = video.videoWidth / video.videoHeight
      boxes.value = latestTimeless.boxes
      return
    }
    latestTimeless = null
  }
  if (!video?.videoHeight) return
  frameAspect.value = video.videoWidth / video.videoHeight
  if (!samples.length) { boxes.value = []; return }
  const t = video.currentTime
  for (let i = samples.length - 1; i >= 0; i--) {
    if (samples[i].pts <= t + 0.25 && t - samples[i].pts < 2) {
      boxes.value = samples[i].boxes
      return
    }
  }
  boxes.value = []
}

function clearBoxes() {
  clearTimeout(detectionExpiry)
  samples = []
  latestTimeless = null
  boxes.value = []
}

// Zoom (transform-origin: 0 0; transform: translate(px,py) scale(S))
const zoomScale = ref(1)
const panX = ref(0)
const panY = ref(0)
let pinchStartDist = 0
let pinchStartScale = 1
let pinchStartPanX = 0
let pinchStartPanY = 0
let pinchMidX = 0
let pinchMidY = 0
let panTouchStartX = 0
let panTouchStartY = 0
let panStartPX = 0
let panStartPY = 0
let isPinching = false

// Swipe
const swipeOffset = ref(0)
let touchStartX = 0
let touchStartY = 0
let touchStartTime = 0
let lastTapTime = 0
let swipeDecided = false
let isHorizontalSwipe = false

// Mouse drag
let mouseDragging = false
let mouseStartX = 0
let mouseStartY = 0
let mouseStartPX = 0
let mouseStartPY = 0

const currentCameraName = computed(() => {
  const cam = cameras.value.find(c => c.id === selectedCamera.value)
  return cam ? (cam.name || cam.id) : ''
})

const currentCameraIndex = computed(() =>
  cameras.value.findIndex(c => c.id === selectedCamera.value)
)

const zoomStyle = computed(() => {
  if (zoomScale.value <= 1 && panX.value === 0 && panY.value === 0) return {}
  return {
    transform: `translate(${panX.value}px, ${panY.value}px) scale(${zoomScale.value})`,
    transformOrigin: '0 0',
    willChange: 'transform'
  }
})

const viewportCursor = computed(() => {
  if (zoomScale.value > 1) return mouseDragging ? 'grabbing' : 'grab'
  return 'default'
})

function onFullscreenChange() {
  if (!document.fullscreenElement && !document.webkitFullscreenElement) {
    isFullscreen.value = false
    fsFallback.value = false
    document.body.style.overflow = ''
  }
}

onMounted(async () => {
  document.addEventListener('visibilitychange', onVisibilityChange)
  document.addEventListener('fullscreenchange', onFullscreenChange)
  document.addEventListener('webkitfullscreenchange', onFullscreenChange)

  const headers = { 'Authorization': `Bearer ${getToken()}` }

  // Try RTSP cameras first
  try {
    const resp = await fetch('/api/cameras', { headers })
    const cams = await resp.json()
    if (cams.length > 0) {
      cameraMode.value = 'rtsp'
      cameras.value = cams
      selectedCamera.value = cams[0].id
      autoConnecting.value = false
      await nextTick()
      startStream()
      return
    }
  } catch {}

  // Fallback to IPeye
  try {
    const resp = await fetch('/api/ipeye/connect', { headers })
    const data = await resp.json()
    if (data.session) {
      cameraMode.value = 'ipeye'
      ipeyeSession.value = data.session
      cameras.value = data.cameras || []
      if (cameras.value.length > 0) {
        selectedCamera.value = cameras.value[0].id
        await nextTick()
        startStream()
      }
    }
  } catch {}
  autoConnecting.value = false
})

onUnmounted(() => {
  unmounted = true
  document.removeEventListener('visibilitychange', onVisibilityChange)
  stopStream()
  document.removeEventListener('fullscreenchange', onFullscreenChange)
  document.removeEventListener('webkitfullscreenchange', onFullscreenChange)
})

async function doIpeyeLogin() {
  loginLoading.value = true
  loginError.value = ''
  try {
    const resp = await fetch('/api/ipeye/login', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${getToken()}` },
      body: JSON.stringify({ login: ipeyeLogin.value, password: ipeyePassword.value })
    })
    const data = await resp.json()
    if (!resp.ok) { loginError.value = data.error || 'Ошибка авторизации'; return }
    cameraMode.value = 'ipeye'
    ipeyeSession.value = data.session
    cameras.value = data.cameras || []
    if (cameras.value.length > 0) {
      selectedCamera.value = cameras.value[0].id
      await nextTick()
      startStream()
    }
    fetch('/api/ipeye/save', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', 'Authorization': `Bearer ${getToken()}` },
      body: JSON.stringify({ login: ipeyeLogin.value, password: ipeyePassword.value })
    }).catch(() => {})
  } catch { loginError.value = 'Сервис видеонаблюдения недоступен' }
  finally { loginLoading.value = false }
}

// --- Stream ---
function stopStream() {
  clearBoxes()
  detectorStatus.value = ''
  disposeViewer?.()
  disposeViewer = null
  showingHD.value = false
  streamStatus.value = ''
}

function onVisibilityChange() {
  if (cameraMode.value !== 'rtsp') return
  if (document.hidden) stopStream()
  else startStream()
}

function startStream() {
  stopStream()
  const camera = cameras.value.find(c => c.id === selectedCamera.value)
  const rtsp = cameraMode.value === 'rtsp'
  if (unmounted || !camera || !videoRef.value || (rtsp ? document.hidden : !ipeyeSession.value)) return
  const protocol = location.protocol === 'https:' ? 'wss:' : 'ws:'
  const query = new URLSearchParams({ camera: camera.id, token: getToken() })
  if (!rtsp) query.set('session', ipeyeSession.value)
  const url = `${protocol}//${location.host}/ws/${rtsp ? 'rtsp' : 'camera'}?${query}`
  streamError.value = ''
  streamStatus.value = 'Подключение...'
  let low, high, lowRetry, highRetry
  disposeViewer = () => {
    clearTimeout(lowRetry)
    clearTimeout(highRetry)
    low?.()
    high?.()
  }
  function detectionHandlers(isActive) {
    return {
      detectorState(state, sample) {
        if (!isActive()) return
        if (state !== 'result') clearBoxes()
        else logDetections(camera.id, sample)
        detectorStatus.value = state === 'busy' ? 'GPU занят' : state === 'unavailable' ? 'недоступен'
          : sample.boxes.length ? `найдено: ${sample.boxes.length}` : 'объектов нет'
        clearTimeout(detectionExpiry)
        detectionExpiry = setTimeout(() => {
          clearBoxes()
          detectorStatus.value = 'нет свежих данных'
        }, 8000)
      },
      detections(sample) {
        if (!isActive()) return
        if (sample.pts == null) {
          // Boxes from another stream/timeline: show the latest result briefly.
          latestTimeless = { boxes: sample.boxes, at: Date.now() }
        } else {
          samples.push(sample)
          if (samples.length > 8) samples.shift()
        }
        syncBoxes()
      }
    }
  }
  function startLow() {
    detectorStatus.value = rtsp ? (camera.detector ? 'ожидаем результат' : 'выключен') : ''
    low = openCameraPlayer(videoRef.value, url, {
      ...detectionHandlers(() => !showingHD.value),
      ready() {
        streamError.value = streamStatus.value = ''
      },
      failed(message) {
        clearBoxes()
        low = null
        streamStatus.value = ''
        streamError.value = message
        if (rtsp) lowRetry = setTimeout(startLow, 3000)
      }
    })
  }
  function startHigh() {
    high = openCameraPlayer(hdVideoRef.value, url + '&quality=high', {
      ...detectionHandlers(() => showingHD.value),
      ready() {
        clearBoxes()
        showingHD.value = true
        detectorStatus.value = rtsp ? (camera.detector ? 'ожидаем результат' : 'выключен') : ''
        streamError.value = streamStatus.value = ''
        clearTimeout(lowRetry)
        low?.()
        low = null
        syncBoxes()
      },
      failed() {
        high = null
        if (showingHD.value) {
          showingHD.value = false
          clearBoxes()
        }
        if (!low) startLow()
        highRetry = setTimeout(startHigh, 30000)
      }
    })
  }
  if (rtsp && camera.hasHD && camera.hdPreloaded) {
    // HD is already running on the server: do not open a second preview RTSP
    // session just to show it while the HD player starts. Fall back to preview
    // in startHigh()'s failed handler if HD cannot connect.
    startHigh()
  } else {
    startLow()
    if (rtsp && camera.hasHD) startHigh()
  }
}

// --- Camera switching ---
async function switchCamera(index) {
  if (index < 0 || index >= cameras.value.length) return
  if (cameras.value[index].id === selectedCamera.value) return
  stopStream()
  resetZoom()
  selectedCamera.value = cameras.value[index].id
  await nextTick()
  startStream()
}

// --- Zoom ---
function resetZoom() {
  zoomScale.value = 1
  panX.value = 0
  panY.value = 0
}

function constrainPan() {
  const el = viewportRef.value
  if (!el || zoomScale.value <= 1) return
  const S = zoomScale.value
  const w = el.clientWidth
  const h = el.clientHeight
  panX.value = Math.max(w * (1 - S), Math.min(0, panX.value))
  panY.value = Math.max(h * (1 - S), Math.min(0, panY.value))
}

function zoomAtPoint(newScale, vpX, vpY) {
  const oldScale = zoomScale.value
  if (newScale <= 1) { resetZoom(); return }
  newScale = Math.min(5, newScale)
  const ratio = newScale / oldScale
  panX.value = vpX - (vpX - panX.value) * ratio
  panY.value = vpY - (vpY - panY.value) * ratio
  zoomScale.value = newScale
  constrainPan()
}

// --- Touch ---
function onTouchStart(e) {
  swipeDecided = false
  isHorizontalSwipe = false

  if (e.touches.length === 2) {
    isPinching = true
    const [t1, t2] = e.touches
    pinchStartDist = Math.hypot(t2.clientX - t1.clientX, t2.clientY - t1.clientY)
    pinchStartScale = zoomScale.value
    pinchStartPanX = panX.value
    pinchStartPanY = panY.value
    const rect = viewportRef.value.getBoundingClientRect()
    pinchMidX = (t1.clientX + t2.clientX) / 2 - rect.left
    pinchMidY = (t1.clientY + t2.clientY) / 2 - rect.top
    e.preventDefault()
    return
  }

  if (e.touches.length === 1) {
    isPinching = false
    const t = e.touches[0]
    touchStartX = t.clientX
    touchStartY = t.clientY
    touchStartTime = Date.now()
    panTouchStartX = t.clientX
    panTouchStartY = t.clientY
    panStartPX = panX.value
    panStartPY = panY.value
  }
}

function onTouchMove(e) {
  if (isPinching && e.touches.length >= 2) {
    e.preventDefault()
    const [t1, t2] = e.touches
    const dist = Math.hypot(t2.clientX - t1.clientX, t2.clientY - t1.clientY)
    const newScale = Math.min(5, Math.max(1, pinchStartScale * dist / pinchStartDist))

    const rect = viewportRef.value.getBoundingClientRect()
    const curMidX = (t1.clientX + t2.clientX) / 2 - rect.left
    const curMidY = (t1.clientY + t2.clientY) / 2 - rect.top

    const ratio = newScale / pinchStartScale
    panX.value = curMidX - (pinchMidX - pinchStartPanX) * ratio
    panY.value = curMidY - (pinchMidY - pinchStartPanY) * ratio
    zoomScale.value = newScale

    if (newScale <= 1) { panX.value = 0; panY.value = 0 }
    else constrainPan()
    return
  }

  if (e.touches.length !== 1 || isPinching) return
  const t = e.touches[0]
  const dx = t.clientX - touchStartX
  const dy = t.clientY - touchStartY

  if (!swipeDecided && (Math.abs(dx) > 8 || Math.abs(dy) > 8)) {
    swipeDecided = true
    isHorizontalSwipe = Math.abs(dx) > Math.abs(dy)
  }

  if (zoomScale.value > 1) {
    e.preventDefault()
    panX.value = panStartPX + (t.clientX - panTouchStartX)
    panY.value = panStartPY + (t.clientY - panTouchStartY)
    constrainPan()
    return
  }

  if (isHorizontalSwipe && cameras.value.length > 1) {
    e.preventDefault()
    const max = viewportRef.value ? viewportRef.value.clientWidth * 0.25 : 80
    swipeOffset.value = Math.max(-max, Math.min(max, dx * 0.3))
  }
}

function onTouchEnd(e) {
  if (isPinching) {
    isPinching = false
    if (zoomScale.value <= 1.05) resetZoom()
    else constrainPan()
    return
  }

  swipeOffset.value = 0
  if (e.changedTouches.length !== 1) return
  const t = e.changedTouches[0]
  const dx = t.clientX - touchStartX
  const dy = t.clientY - touchStartY
  const dt = Date.now() - touchStartTime

  if (zoomScale.value <= 1 && Math.abs(dx) > 60 && Math.abs(dx) > Math.abs(dy) * 2 && dt < 500) {
    const idx = currentCameraIndex.value
    if (dx < 0 && idx < cameras.value.length - 1) switchCamera(idx + 1)
    else if (dx > 0 && idx > 0) switchCamera(idx - 1)
    return
  }

  const now = Date.now()
  if (now - lastTapTime < 300 && Math.abs(dx) < 10 && Math.abs(dy) < 10) {
    if (zoomScale.value > 1) {
      resetZoom()
    } else {
      const rect = viewportRef.value.getBoundingClientRect()
      zoomAtPoint(2.5, t.clientX - rect.left, t.clientY - rect.top)
    }
    lastTapTime = 0
    return
  }
  lastTapTime = now
}

// --- Mouse ---
function onWheel(e) {
  const delta = e.deltaY > 0 ? -0.3 : 0.3
  const rect = viewportRef.value.getBoundingClientRect()
  zoomAtPoint(zoomScale.value + delta, e.clientX - rect.left, e.clientY - rect.top)
}

function onMouseDown(e) {
  if (zoomScale.value <= 1) return
  mouseDragging = true
  mouseStartX = e.clientX
  mouseStartY = e.clientY
  mouseStartPX = panX.value
  mouseStartPY = panY.value
  e.preventDefault()
}

function onMouseMove(e) {
  if (!mouseDragging) return
  panX.value = mouseStartPX + (e.clientX - mouseStartX)
  panY.value = mouseStartPY + (e.clientY - mouseStartY)
  constrainPan()
}

function onMouseUp() { mouseDragging = false }

function onDblClick(e) {
  if (zoomScale.value > 1) {
    resetZoom()
  } else {
    const rect = viewportRef.value.getBoundingClientRect()
    zoomAtPoint(2.5, e.clientX - rect.left, e.clientY - rect.top)
  }
}

// --- Fullscreen ---
function exitFs() {
  isFullscreen.value = false
  fsFallback.value = false
  document.body.style.overflow = ''
  document.documentElement.classList.remove('cam-fs-active')
  try {
    if (document.fullscreenElement) document.exitFullscreen()
    else if (document.webkitFullscreenElement) document.webkitExitFullscreen()
  } catch {}
  try { screen.orientation.unlock() } catch {}
}

function enterFsFallback() {
  fsFallback.value = true
  document.body.style.overflow = 'hidden'
  document.documentElement.classList.add('cam-fs-active')
}

function toggleFullscreen() {
  if (isFullscreen.value) {
    exitFs()
    return
  }

  const el = viewportRef.value
  if (!el) return
  isFullscreen.value = true

  const fn = el.requestFullscreen || el.webkitRequestFullscreen
  if (fn) {
    try {
      const p = fn.call(el)
      if (p && p.catch) p.catch(() => {
        const video = showingHD.value ? hdVideoRef.value : videoRef.value
        if (cameraMode.value !== 'rtsp' && video && video.webkitEnterFullscreen) {
          try { video.webkitEnterFullscreen() } catch { enterFsFallback() }
        } else {
          enterFsFallback()
        }
      })
    } catch {
      enterFsFallback()
    }
  } else {
    const video = showingHD.value ? hdVideoRef.value : videoRef.value
    if (cameraMode.value !== 'rtsp' && video && video.webkitEnterFullscreen) {
      try { video.webkitEnterFullscreen() } catch { enterFsFallback() }
    } else {
      enterFsFallback()
    }
  }
  try { screen.orientation.lock('landscape').catch(() => {}) } catch {}
}

// --- Restart streams ---
const showRestartConfirm = ref(false)
const restarting = ref(false)
const restartTotal = ref(0)
const restartDone = ref(0)
const restartCurrent = ref('')

async function doRestartStreams() {
  showRestartConfirm.value = false
  restarting.value = true
  restartDone.value = 0
  restartTotal.value = cameras.value.length
  restartCurrent.value = ''

  try {
    const resp = await fetch('/api/cameras/restart', {
      method: 'POST',
      headers: { 'Authorization': `Bearer ${getToken()}` }
    })

    const reader = resp.body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''

    while (true) {
      const { done, value } = await reader.read()
      if (done) break
      buffer += decoder.decode(value, { stream: true })

      const lines = buffer.split('\n')
      buffer = lines.pop()

      for (const line of lines) {
        if (!line.startsWith('data: ')) continue
        try {
          const msg = JSON.parse(line.slice(6))
          if (msg.event === 'start') restartTotal.value = msg.total
          if (msg.event === 'restarting') restartCurrent.value = msg.name || msg.id
          if (msg.event === 'connected') { restartDone.value = msg.done; restartCurrent.value = '' }
          if (msg.event === 'done') { restartDone.value = msg.total; break }
        } catch {}
      }
    }
  } catch (e) {
    console.error('Restart failed:', e)
  }

  restarting.value = false
  if (selectedCamera.value) {
    stopStream()
    await nextTick()
    startStream()
  }
}

function doIpeyeLogout() {
  stopStream()
  ipeyeSession.value = null
  cameras.value = []
  ipeyeLogin.value = ''
  ipeyePassword.value = ''
  fetch('/api/ipeye/forget', { method: 'DELETE', headers: { 'Authorization': `Bearer ${getToken()}` } }).catch(() => {})
}
</script>

<template>
  <div class="camera-panel">
    <!-- Loading -->
    <div v-if="autoConnecting" class="cam-loading">
      <q-spinner color="primary" size="2em" />
      <div class="q-mt-sm text-grey-6 text-caption">Подключение к камерам...</div>
    </div>

    <!-- Login (IPeye mode only) -->
    <q-card v-else-if="!ipeyeSession && cameraMode !== 'rtsp'" dark class="section-card">
      <q-card-section>
        <div class="section-title">Видеонаблюдение</div>
        <q-input v-model="ipeyeLogin" filled dense dark label="Логин IPeye" class="q-mb-sm" />
        <q-input v-model="ipeyePassword" filled dense dark label="Пароль" type="password"
                 class="q-mb-sm" @keyup.enter="doIpeyeLogin" />
        <q-btn label="Войти" color="primary" no-caps class="full-width"
               :loading="loginLoading" @click="doIpeyeLogin" />
        <div v-if="loginError" class="text-negative q-mt-sm text-caption">{{ loginError }}</div>
      </q-card-section>
    </q-card>

    <!-- Camera viewer -->
    <template v-if="ipeyeSession || cameraMode === 'rtsp'">
      <div v-if="cameras.length === 0 && !autoConnecting" class="cam-empty">
        <span class="material-icons" style="font-size:48px;color:#555;">videocam_off</span>
        <div class="q-mt-sm text-grey-6">Нет доступных камер</div>
        <q-btn flat dense color="grey-5" no-caps label="Выйти" class="q-mt-md" @click="doIpeyeLogout" />
      </div>

      <q-card v-else dark class="section-card camera-card">
        <q-card-section class="q-pa-none" :class="{ 'viewer-with-log': cameraMode === 'rtsp' }">
          <div ref="viewportRef" class="video-viewport" :style="{ cursor: viewportCursor }"
               @touchstart="onTouchStart"
               @touchmove="onTouchMove"
               @touchend="onTouchEnd"
               @wheel.prevent="onWheel"
               @dblclick="onDblClick"
               @mousedown="onMouseDown"
               @mousemove="onMouseMove"
               @mouseup="onMouseUp"
               @mouseleave="onMouseUp">

            <div class="video-track" :style="{ transform: `translateX(${swipeOffset}px)` }">
              <video ref="videoRef" autoplay muted playsinline disableRemotePlayback
                     @timeupdate="syncBoxes" @loadeddata="syncBoxes" @seeked="syncBoxes" @resize="syncBoxes"
                     class="video-el" :class="{ standby: showingHD }" :style="zoomStyle" />
              <video v-if="cameraMode === 'rtsp'" ref="hdVideoRef" autoplay muted playsinline disableRemotePlayback
                     @timeupdate="syncBoxes" @loadeddata="syncBoxes" @seeked="syncBoxes" @resize="syncBoxes"
                     class="video-el" :class="{ standby: !showingHD }" :style="zoomStyle" />
              <svg v-if="boxes.length" class="object-overlay" aria-hidden="true"
                   :viewBox="`0 0 ${frameAspect * 1000} 1000`" :style="zoomStyle">
                <g v-for="({ xyxy: [x, y, right, bottom], label }, i) in boxes" :key="i">
                  <rect :x="x * frameAspect * 1000" :y="y * 1000"
                        :width="(right - x) * frameAspect * 1000" :height="(bottom - y) * 1000"
                        fill="none" stroke="#38ff90" stroke-width="2" vector-effect="non-scaling-stroke" />
                  <text :x="x * frameAspect * 1000 + 4" :y="Math.max(32, y * 1000 - 4)"
                        fill="#38ff90" stroke="#111" stroke-width="4" paint-order="stroke"
                        font-size="32">{{ label }}</text>
                </g>
              </svg>
            </div>

            <!-- Top controls: name + buttons in one bar -->
            <div class="ctrl-top" :class="{ 'ctrl-top--fs': isFullscreen }">
              <div class="ctrl-name-area">
                <span v-if="zoomScale > 1" class="zoom-pill">{{ zoomScale.toFixed(1) }}x</span>
                <span class="ctrl-name">{{ currentCameraName }}</span>
              </div>
              <div class="ctrl-actions">
                <button v-if="zoomScale > 1" class="ctrl-btn" @click.stop="resetZoom" title="Сбросить зум">
                  <span class="material-icons">zoom_out_map</span>
                </button>
                <button class="ctrl-btn" @click.stop="toggleFullscreen"
                        :title="isFullscreen ? 'Выйти из полного экрана' : 'Полный экран'">
                  <span class="material-icons">{{ isFullscreen ? 'fullscreen_exit' : 'fullscreen' }}</span>
                </button>
                <button v-if="cameraMode === 'ipeye'" class="ctrl-btn ctrl-btn--danger" @click.stop="doIpeyeLogout" title="Выйти из аккаунта">
                  <span class="material-icons">logout</span>
                </button>
              </div>
              <span v-if="detectorStatus" class="detector-status">YOLO: {{ detectorStatus }}</span>
            </div>

            <!-- Bottom controls: dot indicators -->
            <div v-if="cameras.length > 1" class="ctrl-bottom">
              <div class="cam-dots">
                <span v-for="(cam, i) in cameras" :key="cam.id"
                      class="cam-dot" :class="{ active: cam.id === selectedCamera }"
                      @click.stop="switchCamera(i)" />
              </div>
            </div>

            <!-- Status overlay -->
            <div v-if="streamStatus" class="stream-overlay">
              <q-spinner color="primary" size="2em" />
              <div class="q-mt-sm">{{ streamStatus }}</div>
            </div>

            <!-- Error overlay -->
            <div v-if="streamError && !streamStatus" class="stream-overlay">
              <span class="material-icons q-mb-sm" style="font-size:36px;color:#f44336;">error_outline</span>
              <div class="text-negative q-mb-md" style="max-width:240px;text-align:center;">{{ streamError }}</div>
              <q-btn outline dense color="primary" no-caps label="Повторить" icon="refresh" @click="startStream" />
            </div>
          </div>
          <aside v-if="cameraMode === 'rtsp'" class="detection-log" aria-label="Журнал распознавания">
            <h3>Журнал распознавания</h3>
            <div v-if="detectorStatus" class="log-status">YOLO: {{ detectorStatus }}</div>
            <p v-if="!detectionLog.length">Обнаружений пока нет</p>
            <table v-else>
              <thead><tr><th>Время</th><th>Объект</th><th>Уверенность</th></tr></thead>
              <tbody><tr v-for="row in detectionLog" :key="row.id">
                <td>{{ row.time }}</td><td>{{ row.label }}</td><td>{{ row.probability }}</td>
              </tr></tbody>
            </table>
          </aside>
        </q-card-section>
      </q-card>

      <!-- Camera grid selector -->
      <div v-if="cameras.length > 1" class="cam-grid">
        <button v-for="(cam, i) in cameras" :key="'thumb-' + cam.id"
                class="cam-thumb" :class="{ 'cam-thumb--active': cam.id === selectedCamera }"
                @click="switchCamera(i)">
          <div class="cam-thumb-preview">
            <span class="material-icons cam-thumb-icon">videocam</span>
          </div>
          <span class="cam-thumb-name">{{ cam.name || cam.id }}</span>
        </button>
      </div>

      <!-- Restart button -->
      <button v-if="cameraMode === 'rtsp'" class="restart-btn glass" @click="showRestartConfirm = true">
        <span class="material-icons">refresh</span>
        <span>Перезапустить камеры</span>
      </button>
    </template>

    <!-- Restart confirmation dialog -->
    <Teleport to="body">
      <div v-if="showRestartConfirm" class="modal-overlay" @click.self="showRestartConfirm = false">
        <div class="modal-card glass">
          <div class="modal-title">Перезапустить камеры?</div>
          <p class="modal-text">Все RTSP потоки будут переподключены. Видео временно будет недоступно.</p>
          <div class="modal-actions">
            <button class="modal-btn modal-btn--cancel" @click="showRestartConfirm = false">Отмена</button>
            <button class="modal-btn modal-btn--confirm" @click="doRestartStreams">Перезапустить</button>
          </div>
        </div>
      </div>
    </Teleport>

    <!-- Restart progress overlay -->
    <Teleport to="body">
      <div v-if="restarting" class="modal-overlay">
        <div class="modal-card glass" style="text-align:center;">
          <div class="modal-title">Переподключение камер</div>
          <div class="restart-progress">
            <div class="restart-bar">
              <div class="restart-bar-fill" :style="{ width: restartTotal ? (restartDone / restartTotal * 100) + '%' : '0%' }"></div>
            </div>
            <div class="restart-status">
              <span class="restart-count">{{ restartDone }} / {{ restartTotal }}</span>
              <span v-if="restartCurrent" class="restart-current">{{ restartCurrent }}...</span>
            </div>
          </div>
          <q-spinner v-if="restartDone < restartTotal" color="primary" size="1.5em" class="q-mt-md" />
          <div v-else class="q-mt-md" style="color:#2ee8b7;">
            <span class="material-icons">check_circle</span>
          </div>
        </div>
      </div>
    </Teleport>
  </div>
</template>

<style scoped>
.section-card {
  background: rgba(255, 255, 255, 0.04) !important;
  backdrop-filter: blur(16px) saturate(150%);
  -webkit-backdrop-filter: blur(16px) saturate(150%);
  border: 1px solid rgba(255, 255, 255, 0.06);
  border-radius: 16px;
  box-shadow: 0 4px 16px rgba(0, 0, 0, 0.12),
              inset 0 1px 0 rgba(255, 255, 255, 0.04);
}
.section-title { font-size: 0.85rem; font-weight: 600; color: #aaa; text-transform: uppercase; letter-spacing: 0.5px; margin-bottom: 10px; }

.cam-loading, .cam-empty {
  display: flex; flex-direction: column; align-items: center; justify-content: center;
  padding: 48px 16px; text-align: center;
}

.camera-card { overflow: hidden; }

/* --- Viewport --- */
.video-viewport {
  position: relative;
  background: #000;
  border-radius: 16px;
  overflow: hidden;
  touch-action: none;
  user-select: none;
  -webkit-user-select: none;
  min-height: 200px;
  line-height: 0;
}

.video-track {
  position: relative;
  width: 100%;
  transition: transform 0.15s ease-out;
}

.video-el {
  display: block;
  width: 100%;
  height: auto;
}

.video-el.standby { position: absolute; inset: 0; opacity: 0; pointer-events: none; }
.viewer-with-log { display: grid; grid-template-columns: minmax(0, 1fr) minmax(230px, 30%); align-items: start; }
.detection-log { padding: 10px 12px; max-height: 330px; overflow: auto; font-size: 12px; }
.detection-log h3 { margin: 0 0 8px; font-size: 14px; line-height: 1.4; }
.detection-log p, .detection-log th { color: #aaa; }
.detection-log table { width: 100%; border-collapse: collapse; font-variant-numeric: tabular-nums; }
.detection-log th, .detection-log td { padding: 4px 2px; text-align: left; }
.detection-log td:last-child, .detection-log th:last-child { text-align: right; }
@media (max-width: 760px) {
  .viewer-with-log { grid-template-columns: minmax(0, 1fr); }
  .detection-log { max-height: 180px; }
}
.object-overlay { position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }

/* --- Top controls --- */
.ctrl-top {
  position: absolute;
  top: 0; left: 0; right: 0;
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  line-height: 1.4;
  align-items: center;
  justify-content: space-between;
  padding: 8px 6px 22px;
  background: linear-gradient(180deg, rgba(0,0,0,0.6) 0%, rgba(0,0,0,0.15) 70%, transparent 100%);
  pointer-events: none;
  z-index: 4;
}
.ctrl-top--fs { padding: 14px 14px 28px; }
.detector-status {
  grid-column: 1 / -1;
  justify-self: start;
  max-width: 100%;
  margin-top: 4px;
  padding: 3px 8px;
  border-radius: 6px;
  background: rgba(0, 0, 0, .8);
  color: #fff;
  font-size: 15px;
  font-weight: 600;
  overflow-wrap: anywhere;
}
.log-status { font-size: 15px; line-height: 1.4; margin-bottom: 8px; color: #fff; }

.ctrl-name-area {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  overflow: hidden;
}

.ctrl-name {
  color: #fff;
  font-size: 0.85rem;
  font-weight: 500;
  text-shadow: 0 1px 4px rgba(0,0,0,0.9);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

.zoom-pill {
  background: rgba(255,255,255,0.18);
  color: #fff;
  font-size: 0.7rem;
  font-weight: 600;
  padding: 1px 7px;
  border-radius: 8px;
  white-space: nowrap;
  flex-shrink: 0;
  backdrop-filter: blur(4px);
  -webkit-backdrop-filter: blur(4px);
}

.ctrl-actions {
  display: flex;
  gap: 4px;
  flex-shrink: 0;
  pointer-events: auto;
}

.ctrl-btn {
  width: 34px; height: 34px;
  border-radius: 50%;
  border: none;
  cursor: pointer;
  background: rgba(0,0,0,0.35);
  color: rgba(255,255,255,0.85);
  display: flex;
  align-items: center;
  justify-content: center;
  transition: background 0.15s, color 0.15s;
  backdrop-filter: blur(4px);
  -webkit-backdrop-filter: blur(4px);
}
.ctrl-btn:active { background: rgba(255,255,255,0.15); }
.ctrl-btn .material-icons { font-size: 20px; }
.ctrl-btn--danger:active { background: rgba(244,67,54,0.3); color: #f44336; }

.ctrl-top--fs .ctrl-btn { width: 42px; height: 42px; }
.ctrl-top--fs .ctrl-btn .material-icons { font-size: 24px; }

@media (hover: hover) {
  .ctrl-btn:hover { background: rgba(255,255,255,0.15); }
  .ctrl-btn--danger:hover { background: rgba(244,67,54,0.25); color: #f44336; }
}

/* --- Bottom controls --- */
.ctrl-bottom {
  position: absolute;
  bottom: 0; left: 0; right: 0;
  display: flex;
  justify-content: center;
  padding: 18px 8px 10px;
  background: linear-gradient(0deg, rgba(0,0,0,0.4) 0%, transparent 100%);
  pointer-events: none;
  z-index: 4;
}

.cam-dots {
  display: flex;
  gap: 8px;
  pointer-events: auto;
}

.cam-dot {
  width: 8px; height: 8px;
  border-radius: 50%;
  background: rgba(255,255,255,0.35);
  cursor: pointer;
  transition: all 0.25s ease;
}
.cam-dot.active {
  background: #fff;
  transform: scale(1.4);
  box-shadow: 0 0 6px rgba(255,255,255,0.4);
}
.cam-dot:not(.active):active { background: rgba(255,255,255,0.7); }

@media (hover: hover) {
  .cam-dot:not(.active):hover { background: rgba(255,255,255,0.65); }
}

/* --- Overlays --- */
.stream-overlay {
  position: absolute; inset: 0;
  display: flex; flex-direction: column;
  align-items: center; justify-content: center;
  background: rgba(0, 0, 0, 0.88);
  color: #aaa; font-size: 0.9rem;
  z-index: 5;
}

/* --- Fullscreen (native API) — separate rules so vendor prefix doesn't invalidate the other --- */
.video-viewport:fullscreen {
  background: #000;
  display: flex; align-items: center; justify-content: center;
  border-radius: 0;
}
.video-viewport:fullscreen .video-track {
  width: 100%; height: 100%;
}
.video-viewport:fullscreen .video-el {
  width: 100%; height: 100%;
  object-fit: contain;
}

.video-viewport:-webkit-full-screen {
  background: #000;
  display: flex; align-items: center; justify-content: center;
  border-radius: 0;
}
.video-viewport:-webkit-full-screen .video-track {
  width: 100%; height: 100%;
}
.video-viewport:-webkit-full-screen .video-el {
  width: 100%; height: 100%;
  object-fit: contain;
}

/* --- Fullscreen CSS fallback — uses class on <html> to escape containment --- */

/* --- Responsive controls --- */
@media (min-width: 768px) {
  .ctrl-btn { width: 38px; height: 38px; }
  .ctrl-btn .material-icons { font-size: 22px; }
  .ctrl-name { font-size: 0.9rem; }
}

@media (max-width: 359px) {
  .ctrl-btn { width: 30px; height: 30px; }
  .ctrl-btn .material-icons { font-size: 18px; }
  .ctrl-name { font-size: 0.78rem; }
  .ctrl-top { padding: 6px 4px 18px; }
}

/* --- Camera grid --- */
.cam-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 10px;
  margin-top: 12px;
}

.cam-thumb {
  background: rgba(255, 255, 255, 0.04);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  border: 1px solid rgba(255, 255, 255, 0.06);
  border-radius: 14px;
  overflow: hidden;
  cursor: pointer;
  padding: 0;
  text-align: left;
  color: inherit;
  transition: border-color 0.25s, box-shadow 0.25s;
}

.cam-thumb--active {
  border-color: rgba(46, 232, 183, 0.4);
  box-shadow: 0 0 16px rgba(46, 232, 183, 0.1);
}

.cam-thumb-preview {
  aspect-ratio: 16/9;
  background: rgba(0, 0, 0, 0.3);
  display: flex;
  align-items: center;
  justify-content: center;
}

.cam-thumb-icon {
  font-size: 28px;
  color: rgba(255, 255, 255, 0.12);
}

.cam-thumb-name {
  display: block;
  padding: 8px 10px;
  font-size: 0.8rem;
  color: #aaa;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

@media (hover: hover) {
  .cam-thumb:hover { border-color: rgba(255, 255, 255, 0.15); }
  .cam-thumb--active:hover { border-color: rgba(46, 232, 183, 0.5); }
}

@media (min-width: 768px) {
  .cam-grid { grid-template-columns: repeat(3, 1fr); gap: 12px; }
}

/* --- Restart button --- */
.restart-btn {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 8px;
  width: 100%;
  margin-top: 12px;
  padding: 12px 16px;
  cursor: pointer;
  color: #aaa;
  font-size: 0.85rem;
  transition: color 0.2s, background 0.2s;
}
.restart-btn:active { background: rgba(255, 255, 255, 0.08); }
.restart-btn .material-icons { font-size: 20px; }

@media (hover: hover) {
  .restart-btn:hover { color: #2ee8b7; background: rgba(46, 232, 183, 0.06); }
}

/* --- Modal --- */
.modal-overlay {
  position: fixed;
  inset: 0;
  z-index: 100000;
  background: rgba(0, 0, 0, 0.7);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px;
}

.modal-card {
  width: 100%;
  max-width: 360px;
  padding: 24px;
}

.modal-title {
  font-size: 1.1rem;
  font-weight: 600;
  color: #eee;
  margin-bottom: 8px;
}

.modal-text {
  font-size: 0.85rem;
  color: #888;
  margin: 0 0 20px;
  line-height: 1.5;
}

.modal-actions {
  display: flex;
  gap: 10px;
  justify-content: flex-end;
}

.modal-btn {
  padding: 8px 20px;
  border-radius: 10px;
  border: none;
  font-size: 0.85rem;
  font-weight: 500;
  cursor: pointer;
  transition: background 0.15s;
}

.modal-btn--cancel {
  background: rgba(255, 255, 255, 0.08);
  color: #aaa;
}
.modal-btn--cancel:active { background: rgba(255, 255, 255, 0.15); }

.modal-btn--confirm {
  background: #2ee8b7;
  color: #0a0e1a;
}
.modal-btn--confirm:active { background: #26c99e; }

/* --- Restart progress --- */
.restart-progress {
  margin-top: 16px;
}

.restart-bar {
  height: 6px;
  border-radius: 3px;
  background: rgba(255, 255, 255, 0.08);
  overflow: hidden;
}

.restart-bar-fill {
  height: 100%;
  background: #2ee8b7;
  border-radius: 3px;
  transition: width 0.5s ease;
}

.restart-status {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-top: 8px;
  font-size: 0.82rem;
}

.restart-count {
  color: #2ee8b7;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}

.restart-current {
  color: #666;
}
</style>

<!-- Unscoped: fullscreen fallback targets elements outside component scope -->
<style>
html.cam-fs-active .camera-panel .section-card {
  backdrop-filter: none !important;
  -webkit-backdrop-filter: none !important;
  overflow: visible !important;
  background: transparent !important;
  border-color: transparent !important;
  box-shadow: none !important;
}
html.cam-fs-active .camera-panel .q-card__section {
  overflow: visible !important;
}
html.cam-fs-active .camera-panel .video-viewport {
  position: fixed !important;
  inset: 0 !important;
  z-index: 99999 !important;
  border-radius: 0 !important;
  min-height: 100dvh;
  width: 100vw !important;
  height: 100dvh !important;
  display: flex;
  align-items: center;
  justify-content: center;
}
html.cam-fs-active .camera-panel .video-track {
  width: 100%;
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
}
html.cam-fs-active .camera-panel .object-overlay { transform: none !important; }
html.cam-fs-active .camera-panel .video-el {
  width: 100% !important;
  height: 100% !important;
  object-fit: contain;
  transform: none !important;
}
html.cam-fs-active .camera-panel .cam-grid,
html.cam-fs-active .camera-panel .cam-empty,
html.cam-fs-active .camera-panel .cam-loading {
  display: none !important;
}
html.cam-fs-active .bnav,
html.cam-fs-active .sidebar,
html.cam-fs-active .hdr-m,
html.cam-fs-active .hdr-d {
  display: none !important;
}
</style>
