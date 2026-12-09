import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const mock = vi.hoisted(() => ({ probeMarkers: vi.fn() }))
vi.mock('./engine', () => ({ probeMarkers: mock.probeMarkers }))

import { LiveCamera, isStable } from './LiveCamera'

function setupMedia(opts: { torch?: boolean; reject?: boolean } = {}) {
  const stop = vi.fn()
  const applyConstraints = vi.fn().mockResolvedValue(undefined)
  const track = {
    stop,
    getCapabilities: () => (opts.torch ? { torch: true } : {}),
    applyConstraints,
  }
  const stream = { getTracks: () => [track], getVideoTracks: () => [track] } as unknown as MediaStream
  const getUserMedia = opts.reject
    ? vi.fn().mockRejectedValue(new Error('Permission denied'))
    : vi.fn().mockResolvedValue(stream)

  Object.defineProperty(navigator, 'mediaDevices', {
    configurable: true,
    value: { getUserMedia },
  })
  return { stop, applyConstraints, getUserMedia }
}

function mockVideoAndCanvas() {
  vi.spyOn(HTMLMediaElement.prototype, 'play').mockResolvedValue(undefined)
  Object.defineProperty(HTMLVideoElement.prototype, 'videoWidth', { configurable: true, get: () => 1280 })
  Object.defineProperty(HTMLVideoElement.prototype, 'videoHeight', { configurable: true, get: () => 720 })
  const fakeImg = (w: number, h: number) => ({ width: w, height: h, data: new Uint8ClampedArray(w * h * 4) }) as ImageData
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockImplementation(function (this: HTMLCanvasElement) {
    return {
      drawImage: vi.fn(),
      getImageData: (_x: number, _y: number, w: number, h: number) => fakeImg(w, h),
    } as unknown as CanvasRenderingContext2D
  })
}

beforeEach(() => {
  mock.probeMarkers.mockReset()
})

afterEach(() => {
  vi.useRealTimers()
  vi.restoreAllMocks()
  Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: undefined })
})

describe('isStable', () => {
  const base: Record<0 | 1 | 2 | 3, [number, number]> = { 0: [0.1, 0.1], 1: [0.9, 0.1], 2: [0.9, 0.9], 3: [0.1, 0.9] }
  it('returns true when all 4 markers stay within threshold and false on motion or missing marker', () => {
    expect(isStable(base, { 0: [0.11, 0.11], 1: [0.9, 0.1], 2: [0.9, 0.9], 3: [0.1, 0.9] })).toBe(true)
    expect(isStable(base, { 0: [0.2, 0.1], 1: [0.9, 0.1], 2: [0.9, 0.9], 3: [0.1, 0.9] })).toBe(false)
    expect(isStable(base, { 0: [0.1, 0.1], 1: [0.9, 0.1], 2: [0.9, 0.9] })).toBe(false)
  })
})

describe('LiveCamera', () => {
  it('auto-captures after 3 stable ready frames and stops tracks', async () => {
    vi.useFakeTimers()
    const { stop } = setupMedia()
    mockVideoAndCanvas()
    const stableProbe = {
      markers: { 0: [0.1, 0.1], 1: [0.9, 0.1], 2: [0.9, 0.9], 3: [0.1, 0.9] },
      found: [0, 1, 2, 3],
      missing: [],
      ready: true,
    }
    const movedProbe = {
      markers: { 0: [0.3, 0.3], 1: [0.9, 0.1], 2: [0.9, 0.9], 3: [0.1, 0.9] },
      found: [0, 1, 2, 3],
      missing: [],
      ready: true,
    }
    mock.probeMarkers
      .mockReturnValueOnce(stableProbe)
      .mockReturnValueOnce(movedProbe) // resets streak to 1
      .mockReturnValueOnce(movedProbe) // streak 2
      .mockReturnValueOnce(movedProbe) // streak 3 -> capture!

    const onCapture = vi.fn()
    render(
      <LiveCamera
        onCapture={onCapture}
        onCancel={vi.fn()}
        onFallbackFile={vi.fn()}
        onPickGallery={vi.fn()}
        probeIntervalMs={100}
        stableFramesRequired={3}
      />,
    )

    await act(async () => { await Promise.resolve() })
    await act(async () => { vi.advanceTimersByTime(100) }) // frame 1 (stableProbe)
    await act(async () => { vi.advanceTimersByTime(100) }) // frame 2 (moved -> reset to 1)
    expect(onCapture).not.toHaveBeenCalled()

    await act(async () => { vi.advanceTimersByTime(100) }) // frame 3 (streak 2)
    expect(onCapture).not.toHaveBeenCalled()

    await act(async () => { vi.advanceTimersByTime(100) }) // frame 4 (streak 3 -> capture!)
    expect(onCapture).toHaveBeenCalledTimes(1)
    expect(onCapture.mock.calls[0][0]).toMatchObject({ width: 1280, height: 720 })
    expect(stop).toHaveBeenCalled()
  })

  it('captures immediately on manual shutter and stops stream on unmount', async () => {
    const { stop, applyConstraints } = setupMedia({ torch: true })
    mockVideoAndCanvas()
    const user = userEvent.setup()
    const onCapture = vi.fn()
    const { unmount } = render(
      <LiveCamera onCapture={onCapture} onCancel={vi.fn()} onFallbackFile={vi.fn()} onPickGallery={vi.fn()} probeIntervalMs={5000} />,
    )

    const torchBtn = await screen.findByRole('button', { name: 'فلاش' })
    await user.click(torchBtn)
    expect(applyConstraints).toHaveBeenCalledWith({ advanced: [{ torch: true }] })

    await user.click(screen.getByRole('button', { name: 'التقاط يدوي' }))
    expect(onCapture).toHaveBeenCalledTimes(1)
    expect(stop).toHaveBeenCalled()

    unmount()
  })

  it('shows Arabic error with fallback buttons when camera permission is denied', async () => {
    setupMedia({ reject: true })
    const user = userEvent.setup()
    const onFallbackFile = vi.fn()
    const onPickGallery = vi.fn()
    render(
      <LiveCamera onCapture={vi.fn()} onCancel={vi.fn()} onFallbackFile={onFallbackFile} onPickGallery={onPickGallery} />,
    )

    expect(await screen.findByRole('alert')).toHaveTextContent(/تعذّر فتح الكاميرا المباشرة/)
    await user.click(screen.getByRole('button', { name: 'استخدام كاميرا الهاتف العادية' }))
    expect(onFallbackFile).toHaveBeenCalledTimes(1)
    await user.click(screen.getByRole('button', { name: 'اختر من المعرض' }))
    expect(onPickGallery).toHaveBeenCalledTimes(1)
  })
})
