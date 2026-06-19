# CURRENT STATE — Hardware Zero-Trust IoT
# (auto-maintained by each session; newest state only)

Completed:
- [Phase 6 — AI Defense Model Training] — verify PASS (9/9) — key metrics: test_accuracy=99.81% (>=97), f1_macro=99.81% (>=96), fp_rate=0.00% (<=2), fn_rate=0.21% (<=1), AUC=1.0, tflite=0.97MB (<50), test_coverage=93.6% (>=85); full repo suite 182 tests pass
- Phases 0-5: fully verified — condensed to VERIFIED-PHASES LEDGER below

Current progress:
- Phase 6 fully complete. CNN-LSTM side-channel attack detector trained + deployed.
- model_trainer.py: build_model = exact spec arch (Conv1D 64/128/256 + BN + MaxPool + Dropout -> LSTM 128(seq)+64 -> Dense 128/64 -> 8 softmax). LSTMs use unroll=True (post-pool seq is fixed 25 steps) which is REQUIRED for pure-builtin float16 TFLite that loads on the stock interpreter (normal LSTM -> Flex ops -> interpreter can't allocate). ModelTrainer.train/evaluate/save_model/convert_to_tflite/get_confusion_matrix/plot_training_curves. Adam(lr1e-3,weight_decay1e-5), sparse_cce, balanced class weights, EarlyStopping/ReduceLROnPlateau/ModelCheckpoint callbacks, augmentation (gaussian std0.01 + time-shift +/-5).
- inference_engine.py: InferenceEngine loads .h5 or .tflite; predict tiles an 80-dim vector to (1,100,80). 8 classes.
- attack_classifier.py: AttackType(8 enum), ClassificationResult (dict-like: __getitem__/__contains__/get/to_dict), AttackClassifier() classify/classify_batch/get_attack_severity(LOW/MED/HIGH/CRITICAL)/get_recommended_action/update_model(hot-swap)/get_model_version. Kept AttackEvent for response_engine.
- response_engine.py: extended ATTACK_RESPONSE_MAP with cache/combined + uppercase AttackType.name keys (back-compat preserved).
- models/train_model.py: full pipeline -> models/trained/{zerotrust_ai_v1.h5 (gitignored), .tflite, model_metadata.json, confusion_matrix.png, training_curves.png, training_report.json}. Includes RandomForest baseline + explicit limitations note.
- DATA<->MODEL bridge: Phase-5 dataset is per-vector 80-dim; a training "sequence" = a bag of 100 i.i.d. same-class vectors (no real temporal order). HONESTY (patent/paper, see [[project-patent-research-goal]]): the 8 synthetic classes are ~100% separable (RandomForest baseline = 1.0), so 99.81% reflects generator separability, NOT validated silicon. Documented in training_report.json "limitations" + module docstring. For publication: validate on a real SCA dataset (ASCAD/DPA-contest).
- tests/unit/test_ai_defense.py rewritten (15 tests incl tiny end-to-end train, 93.6% pkg coverage). TF imported via ztf_path.pth (C:\ztf); modules have a sys.path fallback.

Next step:
- Phase 7 — next phase per project plan (likely gateway/API integration: FastAPI service wiring auth + policy + detector into the live closed loop, or real-time inference/streaming). First action: obtain/confirm the Phase 7 spec, then read gateway/ scaffolding before implementing.
- Dependency: dataset.h5 + zerotrust_ai_v1.h5 are gitignored; regenerate via `python models/training_data/generate_dataset.py` then `python models/train_model.py`. TFLite + reports ARE committed as result evidence.

## VERIFIED-PHASES LEDGER (trimmer uses this — do NOT delete)
- [Phase 0]: verified=YES, result_json=verify_phase0_result.json, git_tag=v0
- [Phase 1]: verified=YES, result_json=verify_phase1_result.json, git_tag=v1
- [Phase 2]: verified=YES, result_json=verify_phase2_result.json, git_tag=v2
- [Phase 3]: verified=YES, result_json=verify_phase3_result.json, git_tag=v3
- [Phase 4]: verified=YES, result_json=verify_phase4_result.json, git_tag=v4
- [Phase 5]: verified=YES, result_json=verify_phase5_result.json, git_tag=v5
- [Phase 6]: verified=YES, result_json=verify_phase6_result.json, git_tag=v6
