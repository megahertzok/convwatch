// cwclean LIMIT: 8 kHz mono 16-bit samples in on stdin, the same number out on stdout, with the noise turned down.
// LIMIT is the most it may take away, in dB. At full strength the filter also erases weak voices, so there always is one.
// It reads as it goes, so a recording of any length needs the same small amount of memory.
use anyhow::Result;
use df::tract::{DfParams, DfTract, RuntimeParams};
use ndarray::Array2;
use std::io::{Read, Write};

const UP: usize = 6; // the filter works at 48 kHz
const HALF: usize = 96; // half the length of the resampling filter, at 48 kHz

fn lowpass() -> Vec<f32> {
    let pi = std::f64::consts::PI;
    let h: Vec<f64> = (0..=2 * HALF)
        .map(|i| {
            let (t, w) = (i as f64 - HALF as f64, 2.0 * pi * i as f64 / (2 * HALF) as f64);
            let c = 2.0 * 3800.0 / 48000.0;
            let s = if t == 0.0 { c } else { (pi * c * t).sin() / (pi * t) };
            s * (0.42 - 0.5 * w.cos() + 0.08 * (2.0 * w).cos())
        })
        .collect();
    let sum: f64 = h.iter().sum();
    h.iter().map(|v| (v / sum) as f32).collect()
}

/// The voice loses about 4 dB with the noise. This gives it back and rounds off what would clip.
fn louder(v: f32) -> f32 {
    let a = (v * 1.6).abs();
    (if a < 0.7 { a } else { 0.7 + 0.3 * ((a - 0.7) / 0.3).tanh() }).copysign(v)
}

fn main() -> Result<()> {
    let limit: f32 = std::env::args().nth(1).and_then(|a| a.parse().ok()).unwrap_or(18.0);
    let mut model = DfTract::new(DfParams::default(), &RuntimeParams::default().with_atten_lim(limit))?;
    let (hop, taps) = (model.hop_size, lowpass());
    let small = hop / UP;
    let mut late = (model.fft_size - hop + model.lookahead * hop + 2 * HALF) / UP; // samples until the first real one comes out
    let (mut before, mut after) = (vec![0f32; 2 * HALF + hop], vec![0f32; 2 * HALF + hop]);
    let (mut noisy, mut clean) = (Array2::<f32>::zeros((1, hop)), Array2::<f32>::zeros((1, hop)));
    let (mut input, mut output) = (std::io::stdin().lock(), std::io::BufWriter::new(std::io::stdout().lock()));
    let (mut taken, mut given, mut ended) = (0usize, 0usize, false);
    while !ended || given < taken {
        let mut bytes = vec![0u8; small * 2];
        let mut got = 0;
        while !ended && got < bytes.len() {
            match input.read(&mut bytes[got..])? {
                0 => ended = true,
                n => got += n,
            }
        }
        taken += got / 2;
        before.copy_within(hop.., 0);
        before[2 * HALF..].fill(0.0);
        for (i, b) in bytes[..got / 2 * 2].chunks(2).enumerate() {
            before[2 * HALF + i * UP] = i16::from_le_bytes([b[0], b[1]]) as f32 / 32768.0 * UP as f32;
        }
        for i in 0..hop {
            noisy[[0, i]] = taps.iter().zip(&before[i..]).map(|(a, b)| a * b).sum();
        }
        model.process(noisy.view(), clean.view_mut())?;
        after.copy_within(hop.., 0);
        for i in 0..hop {
            after[2 * HALF + i] = clean[[0, i]];
        }
        for i in 0..small {
            if late > 0 {
                late -= 1;
            } else if given < taken {
                let v: f32 = taps.iter().zip(&after[i * UP..]).map(|(a, b)| a * b).sum();
                output.write_all(&((louder(v) * 32767.0) as i16).to_le_bytes())?;
                given += 1;
            }
        }
    }
    output.flush()?;
    Ok(())
}
