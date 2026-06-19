# CURRENT STATE — Hardware Zero-Trust IoT
# (auto-maintained by each session; newest state only)

Completed:
- [Phase 5 — Side-Channel Acquisition & Feature Eng] — verify PASS (10/10) — key metrics: acquisition=0.66ms (<100), feature_dim=80, feature_extraction=7.05ms (<50), dataset=200000 samples, min_class=12.5%, test_coverage=96.5% (>=85%); full repo suite 172 tests pass
- Phases 0-4: fully verified — condensed to VERIFIED-PHASES LEDGER below

Current progress:
- Phase 5 fully complete. Rewrote all of core/sidechannel/ to the Phase 5 API + added the training-data generator.
- power_monitor.py: PowerMonitor(sampling_rate), PowerTrace dataclass {device_id,timestamp,samples,sampling_rate,operation,metadata}; collect_trace/collect_batch, simulate_normal/spa/dpa/fault, preprocess (Savitzky-Golay denoise + peak-normalise). 10ms@1MHz -> 10000 samples.
- timing_monitor.py: TimingMonitor; measure_operation (perf_counter_ns), detect_timing_anomaly (Welch t-test p<0.001), simulate_timing_attack (RSA exp HW-correlated), simulate_cache_timing (Flush+Reload bimodal), collect_baseline. Dataclasses TimingMeasurement/TimingTrace/TimingBaseline.
- em_monitor.py: EMMonitor; collect_em_trace, simulate_normal_em (broadband+harmonics), simulate_em_attack (narrowband leak tone), get_frequency_spectrum {frequencies,amplitudes,peaks}. EMTrace dataclass.
- feature_extractor.py (CRITICAL): FeatureExtractor.extract(trace, trace_type) -> power=80 (64 FFT bins + 8 DWT db4(3lvl energy+entropy) + 8 stats), timing=20 (12 stats + 8 hist), em=72 (64 FFT + 8 spectral). Plus _compute_snr/_thd, normalize (StandardScaler). All outputs nan_to_num -> finite.
- models/training_data/generate_dataset.py: 8 attack classes, 25000/class -> 200000 traces, 80-dim power features, 70/15/15 stratified split, HDF5 at models/training_data/processed/dataset.h5 (gitignored), + dataset_report.json. Uses VECTORISED batch feature extraction (pywt wavedec axis=1 + vectorised FFT/stats) -> ~100s instead of ~12min. `--per-class 50000` reproduces the full 400k spec.
- New deps installed + added to requirements.txt: PyWavelets==1.9.0, h5py==3.14.0 (db4 DWT + HDF5).
- tests/unit/test_sidechannel.py fully rewritten (25 tests, 96% coverage). conftest's old sample_trace/attack_trace/feature_extractor fixtures left in place (now unused, harmless).

Next step:
- Phase 6 — next phase per project plan (likely the AI detection model: core/ai_defense CNN-LSTM training/inference on dataset.h5, attack_classifier/inference_engine). First action: obtain/confirm the Phase 6 task spec, then read existing scaffolding (core/ai_defense/*.py already exist as stubs) before implementing.
- Dependency: dataset.h5 is gitignored; regenerate with `python models/training_data/generate_dataset.py` if a fresh clone needs it. TensorFlow is installed at C:\ztf (see requirements note) for model training.

## VERIFIED-PHASES LEDGER (trimmer uses this — do NOT delete)
- [Phase 0]: verified=YES, result_json=verify_phase0_result.json, git_tag=v0
- [Phase 1]: verified=YES, result_json=verify_phase1_result.json, git_tag=v1
- [Phase 2]: verified=YES, result_json=verify_phase2_result.json, git_tag=v2
- [Phase 3]: verified=YES, result_json=verify_phase3_result.json, git_tag=v3
- [Phase 4]: verified=YES, result_json=verify_phase4_result.json, git_tag=v4
- [Phase 5]: verified=YES, result_json=verify_phase5_result.json, git_tag=v5
