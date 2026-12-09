import { useCallback, useEffect, useRef, useState } from 'react'
import { probeMarkers, type MarkerProbe } from './engine'
import s from './scan.module.css'

export const supportsLiveCamera = (): boolean =>
  typeof navigator !== 'undefined' && typeof navigator.mediaDevices?.getUserMedia === 'function'

export function isStable(
  prev: MarkerProbe['markers'],
  next: MarkerProbe['markers'],
  maxDelta = 0.025,
): boolean {
  for (const id of [0, 1, 2, 3] as const) {
    const a = prev[id]
    const b = next[id]
    if (!a || !b) return false
    if (Math.hypot(a[0] - b[0], a[1] - b[1]) > maxDelta) return false
  }
  return true
}

export interface LiveCameraProps {
  onCapture: (img: ImageData) => void
  onCancel: () => void
  onFallbackFile: () => void
  onPickGallery: () => void
  probeIntervalMs?: number
  stableFramesRequired?: number
}

const EMPTY_PROBE: MarkerProbe = { markers: {}, found: [], missing: [0, 1, 2, 3], ready: false }
const PROBE_MAX_SIDE = 640

export function LiveCamera({
  onCapture,
  onCancel,
  onFallbackFile,
  onPickGallery,
  probeIntervalMs = 200,
  stableFramesRequired = 3,
}: LiveCameraProps) {
  const videoRef = useRef<HTMLVideoElement>(null)
  const probeCanvasRef = useRef<HTMLCanvasElement | null>(null)
  const streamRef = useRef<MediaStream | null>(null)
  const capturedRef = useRef(false)
  const prevMarkersRef = useRef<MarkerProbe['markers'] | null>(null)
  const stableCountRef = useRef(0)

  const [ready, setReady] = useState(false)
  const [camError, setCamError] = useState(false)
  const [probe, setProbe] = useState<MarkerProbe>(EMPTY_PROBE)
  const [stableCount, setStableCount] = useState(0)
  const [autoCapture, setAutoCapture] = useState(true)
  const [torchSupported, setTorchSupported] = useState(false)
  const [torchOn, setTorchOn] = useState(false)
  const [capturing, setCapturing] = useState(false)

  const stopStream = useCallback(() => {
    const st = streamRef.current
    if (st) {
      for (const t of st.getTracks()) t.stop()
      streamRef.current = null
    }
  }, [])

  const captureFullFrame = useCallback(() => {
    if (capturedRef.current) return
    const v = videoRef.current
    if (!v || !v.videoWidth || !v.videoHeight) return
    capturedRef.current = true
    setCapturing(true)

    const canvas = document.createElement('canvas')
    canvas.width = v.videoWidth
    canvas.height = v.videoHeight
    const ctx = canvas.getContext('2d')
    if (!ctx) {
      capturedRef.current = false
      setCapturing(false)
      return
    }
    ctx.drawImage(v, 0, 0, canvas.width, canvas.height)
    const img = ctx.getImageData(0, 0, canvas.width, canvas.height)
    try {
      navigator.vibrate?.(40)
    } catch {
      /* ignore */
    }
    stopStream()
    onCapture(img)
  }, [onCapture, stopStream])

  useEffect(() => {
    let active = true
    capturedRef.current = false

    const start = async () => {
      try {
        const stream = await navigator.mediaDevices.getUserMedia({
          video: { facingMode: { ideal: 'environment' }, width: { ideal: 1920 }, height: { ideal: 1080 } },
          audio: false,
        })
        if (!active) {
          for (const t of stream.getTracks()) t.stop()
          return
        }
        streamRef.current = stream
        const v = videoRef.current
        if (v) {
          v.srcObject = stream
          await v.play().catch(() => {})
        }
        const track = stream.getVideoTracks()[0]
        const caps = track?.getCapabilities?.() as { torch?: boolean } | undefined
        setTorchSupported(caps?.torch === true)
        setReady(true)
      } catch {
        if (active) setCamError(true)
      }
    }

    void start()

    const onVisibility = () => {
      if (document.hidden) {
        stopStream()
        onCancel()
      }
    }
    document.addEventListener('visibilitychange', onVisibility)

    return () => {
      active = false
      document.removeEventListener('visibilitychange', onVisibility)
      stopStream()
    }
  }, [onCancel, stopStream])

  useEffect(() => {
    if (!ready || camError) return

    const id = window.setInterval(() => {
      if (capturedRef.current) return
      const v = videoRef.current
      if (!v || !v.videoWidth || !v.videoHeight) return

      const scale = Math.min(1, PROBE_MAX_SIDE / Math.max(v.videoWidth, v.videoHeight))
      const pw = Math.max(1, Math.round(v.videoWidth * scale))
      const ph = Math.max(1, Math.round(v.videoHeight * scale))
      let canvas = probeCanvasRef.current
      if (!canvas) {
        canvas = document.createElement('canvas')
        probeCanvasRef.current = canvas
      }
      if (canvas.width !== pw || canvas.height !== ph) {
        canvas.width = pw
        canvas.height = ph
      }
      const ctx = canvas.getContext('2d', { willReadFrequently: true })
      if (!ctx) return

      ctx.drawImage(v, 0, 0, pw, ph)
      const frame = ctx.getImageData(0, 0, pw, ph)
      const res = probeMarkers(frame)
      setProbe(res)

      if (autoCapture && res.ready) {
        const nextCount =
          prevMarkersRef.current && isStable(prevMarkersRef.current, res.markers)
            ? stableCountRef.current + 1
            : 1
        prevMarkersRef.current = res.markers
        stableCountRef.current = nextCount
        setStableCount(nextCount)
        if (nextCount >= stableFramesRequired) {
          captureFullFrame()
        }
      } else {
        prevMarkersRef.current = null
        stableCountRef.current = 0
        setStableCount(0)
      }
    }, probeIntervalMs)

    return () => window.clearInterval(id)
  }, [autoCapture, camError, captureFullFrame, probeIntervalMs, ready, stableFramesRequired])

  const toggleTorch = async () => {
    const track = streamRef.current?.getVideoTracks()[0]
    if (!track) return
    const next = !torchOn
    try {
      await track.applyConstraints({ advanced: [{ torch: next } as MediaTrackConstraintSet] })
      setTorchOn(next)
    } catch {
      setTorchSupported(false)
    }
  }

  const handleCancel = () => {
    stopStream()
    onCancel()
  }

  if (camError) {
    return (
      <div className={s.camError} role="alert">
        <strong>تعذّر فتح الكاميرا المباشرة</strong>
        <p>تحقق من السماح للمتصفح باستخدام الكاميرا، أو استخدم كاميرا الهاتف العادية.</p>
        <div className={s.actions}>
          <button type="button" className={s.primary} onClick={() => { stopStream(); onFallbackFile() }}>
            استخدام كاميرا الهاتف العادية
          </button>
          <button type="button" className={s.secondary} onClick={() => { stopStream(); onPickGallery() }}>
            اختر من المعرض
          </button>
          <button type="button" className={s.link} onClick={handleCancel}>إغلاق</button>
        </div>
      </div>
    )
  }

  const foundCount = probe.found.length
  const statusText = capturing
    ? 'ممتاز! جارٍ الالتقاط…'
    : !ready
      ? 'جارٍ تشغيل الكاميرا…'
      : foundCount === 0
        ? 'وجّه الكاميرا نحو الصفحة كاملة'
        : foundCount < 4
          ? `ظاهر ${foundCount} من 4 أركان — حرّك الكاميرا قليلًا`
          : stableCount >= stableFramesRequired
            ? 'ممتاز! جارٍ الالتقاط…'
            : 'ثبّت يدك قليلًا…'

  const corners: { id: 0 | 1 | 2 | 3; pos: string }[] = [
    { id: 0, pos: s.cornerTL },
    { id: 1, pos: s.cornerTR },
    { id: 2, pos: s.cornerBR },
    { id: 3, pos: s.cornerBL },
  ]

  return (
    <div className={s.cameraBox}>
      <video ref={videoRef} className={s.video} playsInline muted autoPlay />
      <div className={s.overlay} aria-hidden>
        <div className={s.statusPill} role="status" aria-hidden={false}>{statusText}</div>
        <div className={`${s.guide} ${probe.ready ? s.guideReady : ''}`}>
          {corners.map(({ id, pos }) => (
            <span key={id} className={`${s.corner} ${pos} ${probe.found.includes(id) ? s.cornerOk : ''}`} />
          ))}
        </div>
      </div>
      <div className={s.camControls}>
        <button type="button" className={s.camBtn} onClick={handleCancel}>إغلاق</button>
        <button
          type="button"
          className={s.shutter}
          aria-label="التقاط يدوي"
          disabled={!ready || capturing}
          onClick={captureFullFrame}
        />
        <button
          type="button"
          className={`${s.camBtn} ${autoCapture ? s.camBtnOn : ''}`}
          aria-pressed={autoCapture}
          onClick={() => setAutoCapture((v) => !v)}
        >
          تلقائي
        </button>
        {torchSupported && (
          <button
            type="button"
            className={`${s.camBtn} ${torchOn ? s.camBtnOn : ''}`}
            aria-pressed={torchOn}
            onClick={() => void toggleTorch()}
          >
            فلاش
          </button>
        )}
      </div>
    </div>
  )
}
