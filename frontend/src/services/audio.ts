/**
 * Microphone capture and PCM streaming.
 *
 * The browser captures at whatever rate the device prefers (48 kHz on a
 * MacBook), and Whisper wants 16 kHz mono.  Resampling happens here, in an
 * AudioWorklet running on the audio thread, so a busy main thread cannot cause
 * dropouts in the captured audio.
 *
 * The worklet is defined as a string and loaded from a Blob URL rather than a
 * separate file, so the whole capture path survives any bundler configuration
 * without a second build artifact to keep in sync.
 */

const WORKLET_SOURCE = `
class CaptureProcessor extends AudioWorkletProcessor {
  constructor(options) {
    super()
    this.targetRate = options.processorOptions.targetRate
    this.ratio = sampleRate / this.targetRate
    this.offset = 0
    this.buffer = []
    // ~64 ms per message: small enough for a responsive level meter, large
    // enough that we are not posting hundreds of tiny messages per second.
    this.chunk = Math.round(this.targetRate * 0.064)
  }

  process(inputs) {
    const input = inputs[0]
    if (!input || !input[0]) return true
    const channel = input[0]

    // Linear-interpolating decimation. Good enough for speech at 16 kHz and
    // far cheaper than a windowed-sinc filter on the audio thread.
    while (this.offset < channel.length) {
      const index = Math.floor(this.offset)
      const frac = this.offset - index
      const a = channel[index]
      const b = index + 1 < channel.length ? channel[index + 1] : a
      this.buffer.push(a + (b - a) * frac)
      this.offset += this.ratio
    }
    this.offset -= channel.length

    while (this.buffer.length >= this.chunk) {
      const slice = this.buffer.splice(0, this.chunk)
      const pcm = new Int16Array(slice.length)
      let peak = 0
      for (let i = 0; i < slice.length; i++) {
        const s = Math.max(-1, Math.min(1, slice[i]))
        pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff
        const abs = Math.abs(s)
        if (abs > peak) peak = abs
      }
      this.port.postMessage({ pcm: pcm.buffer, peak }, [pcm.buffer])
    }
    return true
  }
}
registerProcessor('capture-processor', CaptureProcessor)
`

export interface MicDevice {
  deviceId: string
  label: string
}

export interface CaptureCallbacks {
  onAudio: (pcm: ArrayBuffer) => void
  onPeak?: (peak: number) => void
  onError?: (message: string) => void
}

export class AudioCapture {
  private context: AudioContext | null = null
  private stream: MediaStream | null = null
  private node: AudioWorkletNode | null = null
  private source: MediaStreamAudioSourceNode | null = null
  private workletUrl: string | null = null

  constructor(private readonly targetRate = 16000) {}

  get active(): boolean {
    return this.node !== null
  }

  /**
   * Enumerating devices only returns labels once permission has been granted,
   * so the caller is expected to have started capture at least once. Callers
   * that have not can still show "Default" and let the browser choose.
   */
  static async devices(): Promise<MicDevice[]> {
    if (!navigator.mediaDevices?.enumerateDevices) return []
    const all = await navigator.mediaDevices.enumerateDevices()
    return all
      .filter((d) => d.kind === 'audioinput')
      .map((d, i) => ({
        deviceId: d.deviceId,
        label: d.label || `Microphone ${i + 1}`,
      }))
  }

  static supported(): boolean {
    return (
      typeof window !== 'undefined' &&
      'AudioContext' in window &&
      navigator.mediaDevices != null &&
      typeof navigator.mediaDevices.getUserMedia === 'function'
    )
  }

  async start(deviceId: string | undefined, callbacks: CaptureCallbacks): Promise<void> {
    if (this.node) return

    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          deviceId: deviceId ? { exact: deviceId } : undefined,
          channelCount: 1,
          // Left on: this is a laptop microphone in a room with other people,
          // and the browser's processing is better than anything we would do
          // ourselves upstream of a 16 kHz downmix.
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      })
    } catch (error) {
      const message =
        error instanceof DOMException && error.name === 'NotAllowedError'
          ? 'Microphone permission was denied. Manual entry still works.'
          : `Could not open the microphone: ${(error as Error).message}`
      callbacks.onError?.(message)
      throw error
    }

    this.context = new AudioContext()
    if (this.context.state === 'suspended') await this.context.resume()

    const blob = new Blob([WORKLET_SOURCE], { type: 'application/javascript' })
    this.workletUrl = URL.createObjectURL(blob)
    await this.context.audioWorklet.addModule(this.workletUrl)

    this.node = new AudioWorkletNode(this.context, 'capture-processor', {
      numberOfInputs: 1,
      numberOfOutputs: 0,
      processorOptions: { targetRate: this.targetRate },
    })
    this.node.port.onmessage = (event) => {
      callbacks.onAudio(event.data.pcm as ArrayBuffer)
      callbacks.onPeak?.(event.data.peak as number)
    }

    this.source = this.context.createMediaStreamSource(this.stream)
    this.source.connect(this.node)
  }

  async stop(): Promise<void> {
    this.source?.disconnect()
    this.node?.port.close()
    this.node?.disconnect()
    this.stream?.getTracks().forEach((track) => track.stop())
    if (this.context && this.context.state !== 'closed') await this.context.close()
    if (this.workletUrl) URL.revokeObjectURL(this.workletUrl)
    this.source = null
    this.node = null
    this.stream = null
    this.context = null
    this.workletUrl = null
  }
}

/** Record a fixed-length clip as a 16 kHz WAV -- used by voice calibration. */
export async function recordClip(
  deviceId: string | undefined,
  durationMs: number,
  onPeak?: (peak: number) => void,
): Promise<Blob> {
  const chunks: Int16Array[] = []
  const capture = new AudioCapture(16000)
  await capture.start(deviceId, {
    onAudio: (pcm) => chunks.push(new Int16Array(pcm)),
    onPeak,
  })
  await new Promise((resolve) => setTimeout(resolve, durationMs))
  await capture.stop()

  const total = chunks.reduce((sum, c) => sum + c.length, 0)
  const merged = new Int16Array(total)
  let offset = 0
  for (const chunk of chunks) {
    merged.set(chunk, offset)
    offset += chunk.length
  }
  return encodeWav(merged, 16000)
}

function encodeWav(samples: Int16Array, sampleRate: number): Blob {
  const buffer = new ArrayBuffer(44 + samples.length * 2)
  const view = new DataView(buffer)
  const write = (offset: number, text: string) => {
    for (let i = 0; i < text.length; i++) view.setUint8(offset + i, text.charCodeAt(i))
  }
  write(0, 'RIFF')
  view.setUint32(4, 36 + samples.length * 2, true)
  write(8, 'WAVE')
  write(12, 'fmt ')
  view.setUint32(16, 16, true)
  view.setUint16(20, 1, true)
  view.setUint16(22, 1, true)
  view.setUint32(24, sampleRate, true)
  view.setUint32(28, sampleRate * 2, true)
  view.setUint16(32, 2, true)
  view.setUint16(34, 16, true)
  write(36, 'data')
  view.setUint32(40, samples.length * 2, true)
  new Int16Array(buffer, 44).set(samples)
  return new Blob([buffer], { type: 'audio/wav' })
}
