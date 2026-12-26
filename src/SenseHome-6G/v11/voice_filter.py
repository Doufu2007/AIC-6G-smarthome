"""Optional local Wiener filter for short mono PCM speech files. No device or network access."""
from pathlib import Path
import sys
import wave


def filter_wave(source, destination):
    import numpy as np
    with wave.open(str(source), 'rb') as wav:
        if (wav.getnchannels(), wav.getsampwidth()) != (1, 2) or not 8000 <= wav.getframerate() <= 48000:
            raise ValueError('mono 16-bit PCM, 8 to 48 kHz required')
        if not 0 < wav.getnframes() <= wav.getframerate() * 60:
            raise ValueError('expected a nonempty short recording up to 60 seconds')
        params = wav.getparams()
        x = np.frombuffer(wav.readframes(wav.getnframes()), dtype='<i2').astype(float)
    # Square-root Hann windows and overlap-add reconstruction. Estimate stationary
    # noise from low-energy frames rather than assuming the opening is silent.
    size = round(params.framerate * .032)
    hop = size // 4
    y = np.pad(x, (size, size))
    win = np.sqrt(np.hanning(size))
    frames = np.lib.stride_tricks.sliding_window_view(y, size)[::hop]
    spec = np.fft.rfft(frames * win)
    power = np.abs(spec)**2
    energy = power.mean(axis=1)
    valid = (energy > 1) & (np.arange(len(energy)) >= 4) & (np.arange(len(energy)) < len(energy)-4)
    if valid.sum() >= 12:
        floor = np.quantile(energy[valid], .2)
        noise = power[valid & (energy <= floor)].mean(axis=0)
        smooth = (np.roll(power, 1, axis=0) + 2*power + np.roll(power, -1, axis=0)) / 4
        gain = np.clip(1 - 1.6 * noise / np.maximum(1, smooth), .05, 1)
        enhanced = np.fft.irfft(spec * gain, n=size) * win
        y.fill(0)
        weights = np.zeros_like(y)
        for i, frame in enumerate(enhanced):
            start = i * hop
            y[start:start+size] += frame
            weights[start:start+size] += win**2
        x = (y / np.maximum(weights, 1e-8))[size:size+len(x)]
    with wave.open(str(destination), 'wb') as out:
        out.setparams(params)
        out.writeframes(np.clip(np.rint(x), -32768, 32767).astype('<i2').tobytes())


if __name__ == '__main__':
    src, dst = map(Path, sys.argv[1:])
    if dst.exists():
        raise FileExistsError('choose a new output file')
    filter_wave(src, dst)
