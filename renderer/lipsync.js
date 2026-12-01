// Turns one analyser frame into VRM viseme weights. Pure function so it can be tested.
// timeData: Float32Array (-1..1), freqData: Uint8Array (0..255 magnitudes), sampleRate: Hz
export function analyzeFrame(timeData, freqData, sampleRate) {
  let sum = 0;
  for (let i = 0; i < timeData.length; i++) sum += timeData[i] * timeData[i];
  const rms = Math.sqrt(sum / Math.max(1, timeData.length));
  const open = Math.min(1, Math.max(0, (rms - 0.012) * 9));

  const hzPerBin = sampleRate / (freqData.length * 2);
  let low = 0, mid = 0, high = 0;
  for (let i = 1; i < freqData.length; i++) {
    const hz = i * hzPerBin, m = freqData[i] / 255;
    if (hz < 700) low += m; else if (hz < 1800) mid += m; else if (hz < 4500) high += m;
  }
  const tot = low + mid + high || 1;
  const l = low / tot, m = mid / tot, h = high / tot;
  return {
    open,
    aa: open * Math.min(1, 0.25 + m * 1.3 + l * 0.3),
    oh: open * l * 0.55,
    ou: open * l * 0.45,
    ee: open * h * 0.7,
    ih: open * h * 0.35,
  };
}
