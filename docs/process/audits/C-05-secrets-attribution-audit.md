# C-05 audit: secrets and AI attribution across full history

Backlog: C-05 (#26). Report only: nothing was rewritten. Rewrite decision facts for O-03 are in section 5.

## 1. Scope and method

| Item | Value |
|---|---|
| Audit base (HEAD of `phase-r3-fixes` when scanned) | `f923993` |
| Refs scanned | `--log-opts=--all`: all refs (2 local heads, 50 remote-tracking, 41 tags, 6 other refs), at HEAD `9509ac8`, which includes the three C-05 commits. |
| Commits scanned | 772 at base `f923993` (`git rev-list --all`, after `git fetch --unshallow`); 775 at HEAD `9509ac8` (gitleaks section 2.0) |
| Tags | 41 (11 annotated, 30 lightweight) |
| Not fetched | `refs/pull/*` (PR refs not present in the clone) |
| Secrets tool | gitleaks v8.30.1 (section 2.0). Default rules, no allowlist. Substitute regex scanner also run (section 2.1). |
| Attribution tool | `git log --all --format=%B` with pattern matches on trailers, footers, session links and vendor names; annotated tag objects read separately. |
| Raw output | Kept outside the repo (scratchpad). Nothing under `results/`. |

## 2. Secrets

### 2.0 Gitleaks (required by PR_ACCEPTANCE A)

Tool: gitleaks v8.30.1, built from source (`go install github.com/zricethezav/gitleaks/v8@v8.30.1`); the version string was not stamped in. Default rules, no allowlist, no `.gitleaks.toml`.

**Correction.** An earlier version of this section said all 353 findings were `REDACTED` placeholders. That was wrong: the run had `--redact=100`, which replaces the secret field with the word `REDACTED` in the report. The unredacted run below replaces that claim. Raw reports are kept outside the repo.

Commands at HEAD `9509ac8`:
- All refs: `gitleaks git . --log-opts="--all" --report-format json --no-banner --exit-code 0`
- PR range: `gitleaks git . --log-opts="f923993..HEAD" --report-format json --no-banner --exit-code 0`

Results:
- **All refs:** 703 commits scanned. 353 findings, all rule `generic-api-key`, 160 distinct values.
- **Commit reconciliation:** 775 commits are reachable from all refs (712 non-merge, 63 merge). 709 non-merge commits add lines. Gitleaks reports 703 scanned. **The 6-commit gap is not explained.**
- **PR range `f923993..9509ac8`:** 3 commits scanned, **0 findings**.

Disposition of the 353 findings. Classes come from location and value shape. The distinct values were not reviewed one by one by a person.

| Class | Findings | Distinct | Location | Disposition |
|---|---|---|---|---|
| A. 64-hex `"key"` field | 64 | 64 | `vlsi/r3/tb/vectors.json` | Deterministic AES/SHA test vectors from `vlsi/r3/tb/gen_vectors.py` (fixed seeds, `random.Random(0x5233)`). Public test material, not a deployed key. |
| B. Device ID in a test harness | 11 | 1 | `deployment/r1/r1_harness.py:1643` and `results/r3_ab/*` | Device identifier passed to `revoke()` in a test. Not a credential. |
| C. Prose `key metrics:` | 4 | 4 | `current_state.md` | False positive (prose). |
| D. Raw log lines `key wipe:` / `credentials revoked:` | 72 | 11 | `results/r2_followups/*_raw/*` | Log output in committed result records. Not found in source outside results. |
| E. 32-hex session key handle | 87 | 72 | `results/*`, `verify_r1_result.json` | Session identifier in result records. Not found in source outside results. |
| F. 64-hex `auth_engine` field | 115 | 8 | `results/r2/*`, `verify_r2_result.json` | Digest/output field in result records. Not found in source outside results. |

Not confirmed as non-secret: class D, E and F values were matched only by location and shape, and no live-system check was done. Live status is still unverified (section 2.3).

### 2.1 Substitute scanner (run in addition to gitleaks)

- Eight rule families: AWS access key IDs, PEM private-key headers, GitHub tokens, Slack tokens, JWTs, ntfy topic URLs, Slack/Discord webhook URLs, and generic `password|secret|token|api_key|pin|passphrase = value` assignments.
- Input: every added line of `git log --all --reverse -p -U0` (about 930 MB of diff).
- Result: 283 raw hits, 127 distinct values (by SHA-256 prefix). Each distinct value is recorded once with its first (introducing) commit.
- Limits: regex-based. Values are not verified against any live system. Values were not printed in this report.

### 2.2 Findings

| # | Finding | Introducing commit | File | Classification | Live? |
|---|---|---|---|---|---|
| S1 | PEM private-key header string | `d8ccabce2f154c8fc5e2043909f265681f981ca9` | `tests/unit/test_r2_hsm_and_mutants.py:55` | Test input: a deliberately malformed `"-----BEGIN PRIVATE KEY-----\nbad"` string. No key material. | No |
| S2 | Secret-shaped test literals (45 and 25 characters) | `0d43394ab` (2026-09-10) | `tests/unit/test_p5_harness.py:48,65` | Test fixtures for log redaction. The second is placed in a `ntfy.example` URL. | No (fixture) |
| S3 | Generic-assignment hit on prose | `faf8d6b96` (2026-10-16) | `current_state.md:24` | False positive: the word "token" in a sentence about a CA token. | n/a |
| S4 | Webhook URL literals (2 commits) | `a60f319a98` (2026-08-10); `4e8eec9c1b` (2026-08-10) | `core/ai_defense/alert_webhook.py`, `alerter.py`, `monitoring_pipeline.py` (docstrings and comments; `a60f319a98` also touches `ZT_ALERT_WEBHOOK_URL` in tests and docs) | Placeholder hosts (`hooks.example`, `127.0.0.1`). Path and topic are redacted here and were not checked for a real value. | No (placeholder hosts) |
| S5 | Pattern `ntfy.sh/<topic>` | none | all refs | 0 matches in all history. This does not prove the topic is absent under another host. | n/a |

Remaining generic-assignment hits (about 213 hits, 115 distinct values). **Their classifications are heuristic and unresolved, not confirmed.** 69 hits are flagged by a placeholder pattern (`example`, `dummy`, `test`, `${`, `getenv` and similar). The rest were not individually reviewed. Only two values passed an entropy filter (length at least 16, mixed letters and digits, entropy above 3.5): S2 and S3. S3 is a false positive and S2 is a test fixture, both confirmed by reading the line. No other value was confirmed as either.

Confirmed-finding index (redacted; full SHAs resolve with `git cat-file -e`):

| Finding | Introducing commit | Path |
|---|---|---|
| S1 | `d8ccabce2f154c8fc5e2043909f265681f981ca9` | `tests/unit/test_r2_hsm_and_mutants.py` |
| S2 | `0d43394ab` | `tests/unit/test_p5_harness.py` |
| S3 | `faf8d6b96` | `current_state.md` |
| S4 | `a60f319a98`, `4e8eec9c1b` | `core/ai_defense/` (placeholder hosts) |

Not checked: each of the 115 values individually (unresolved, see above); the values in `docs/r3_secret_inventory.md` (that file lists signal names, not literal values, so it was not used as a value list).

### 2.3 Live status

No credential was found in history that looks live. Whether any value found by the scanner is live was **not verified**. That needs owner-held access to the systems, which this session does not have.

## 3. AI attribution

Counts are over all refs unless stated. Every commit is listed by full SHA in Appendix A (trailer commits) and Appendix B (session-link commits).

| # | Finding | Count | Where | Commits |
|---|---|---|---|---|
| A1 | Commit message has a Co-Authored-By trailer naming Claude or Anthropic | 352 | all refs; reachable from `origin/phase-r3-fixes`: 352; from `origin/main`: 325 | Appendix A |
| A2 | Trailer model family (counts): Claude Opus 5 161, Opus 5.5 74, Opus 4.8 59, Sonnet 5.5 48, Sonnet 4.6 4, Fable 5 4, Sonnet 5 2 | 352 | same as A1 | Appendix A |
| A3 | Commit message links a claude.ai/code session | 20 | all refs | Appendix B |
| A4 | Commit message has a session-link trailer (a separate trailer line) | 20 | all refs | Appendix B |
| A5 | Robot-emoji footer, "Generated with" footer | 0 | all refs | none |
| A6 | Copilot, Codex, Gemini, OpenAI markers | 0 | all refs | none |
| A7 | Annotated tag message with an AI marker | 0 of 11 | annotated tags | none |
| A8 | Lightweight tags whose commit carries A1 | inherits A1 | lightweight tags (30) | by commit |
| A9 | Placeholder identity `V1702 <t@t>` (repo identity is `V1702 <174097224+V1702@users.noreply.github.com>`) | 3 | remote branches `origin/C-01-ci-required-checks` and `origin/C-01-scratch-stale-stamp` only; not on `phase-r3-fixes` or `main` | `b5c83df7f0fe1da89ca19fddc51355fb552305b6`, `fd558c5889eee4846a300b200db9d23662ad3b13`, `f1f66abe6a3f7d79e07d94af7d311a9aea78a399` |
| A10 | Commit author name differs from committer: author `Sai Vishal Setti`, committer `GitHub` | 35 | all refs | not listed (web-merge pattern, not an AI marker) |

Identity census (author | committer): 734 commits `V1702 <174097224+V1702@users.noreply.github.com>` on both sides; 35 as A10; 3 as A9.

## 4. Not checked

- LFS objects: pointer files only. No `git lfs pull` was run (per CLAUDE.md and `.lfsconfig`).
- `refs/pull/*`, dangling objects, reflogs.
- Whether any scanned value is live (needs owner-held access).
- gitleaks: 703 commits reported as scanned of 775 reachable; the 6-commit gap is not explained (section 2.0).
- The full suite and CI on this branch: this audit makes no code commit, so the suite was not run. Precheck and CI are reported in the PR.

## 5. Rewrite decision facts for O-03 (no rewrite performed)

O-03 (#50, closed) recorded "Decided 2026-12-03: keep history". This section gives the cost of a rewrite; it does not recommend one.

- Earliest trailer commit: `14d3b1ff1` (2026-06-19). Every later commit on `phase-r3-fixes` would get a new SHA: 737 commits descend from it.
- Stamped results: 1203 files under `results/` reference `git_sha`. A rewrite would invalidate each stamp (the stamp rule requires `git_sha == HEAD`).
- A rewrite needs a force-push of every branch and tag (41 tags) and breaks any PR that references a rewritten SHA.
- Pre-existing decision: keep history (O-03).

## Appendix A: trailer commits (352, all refs, full SHA)

5a313e8093fc0af37afe9996e531647e56a9522e
6796c6ebd7e6a1357351b03ffa77617fc294e121
86a6da6a8324fc28a9c44fb61fbdea2b6548cfb8
6a0236556e7404536d939bff92e8cb436b80c03c
e317e590386f678c0781667699edf4baf55c5abf
cd07fa3e48587def46856f935198caa4bd4fbca6
1e1918679671762239539979a05d5475ee6e685a
37180e2e6bd1341e71e44dd201b87491147208ec
095002de874d99e184e79d27b88fd1714afa0649
9b1636e8bd52c4fa8600b36264c47081a4d2225e
963d1e80697f1679f83a0e73e2fd10f53fab66e7
81a1a7fe5772d9c99864d389394eea01d908e0bd
72e791589c339b3decd27be6d9143655eed951e4
8caafac1bdde8cecf0b9053bf263649bff465f8a
66c6b962e3f182565eba3642363c4b0f5353689e
b1c36138b3300353034d253ab1069129ec3a63d8
100b5fc374847985ae8185f81a2fe4ee09027867
6a2b8ed92d83c72fe3887c0b03763527a095cba9
d8fa4f76bc76adcb0fc0dcbd5998316cff801a7a
856df3c842c0e7957dae8b1350f56d1713cb42c7
afaf7cea7c0ca2ea7a386ad5b740f3d6996d85b5
a11a454aab98cc12b1fa262bcf8cfc2847dc347e
846457d0eda73562aa769f2f161b8d3b17cb637c
78b4e0f0025d4f70abe32157ee60defb945931e5
98605cf5a181fac33a93576c8c28c019baa6150f
53a9f435b93b19d9e2fff8b5cacf731da19d4b18
19cf0cfa3c70913e326d645c66c9236a187be0aa
003275f442bf8da6a75666fdf46ac899743bc445
6ffb832f819e891def08bc945ba1cc2b478f167c
70eb42dc6ba9b5d6ed7fe1419534b8373519c312
d3344bbc7c66eff63ae55bc6c5c963ca12082100
13087f1920ae81c19ad049b897b1e9219fffe29a
17bc21801d2def8dd4712bad7b3ce86c255e0244
4d5431e762b70703a8e1fcad63a7352515c7a0d5
a465f317a64840141470b6f8a35529fc4728244a
d7de7293875454794fbc3e017df72b9e2ead7e4e
9da3f7230cfa8c55cf0ae4e2c9167e522189d67c
8722795f9078fd64d567575ec0773990bea195ce
25fdc34a14b69675c75424b73e415cd001754aa9
e919f3f72e0b3bacc5b409c8b2b50d31a7b5565e
ada710d44b0dbf90ba794885d660be6cec02c25b
652da9e1afce6cb2d023e5f5449e41728fda30cc
366e132d6e8ed7d6ca410ca0a71055e52689c61d
4ff42008111121127600cc07abb2dc1b831a72a0
a8432cafee54bcf4f787b0cd9139bb044cbd92e5
a4e690e0470b982a3814db32bb0797fc728c011d
bcfdadd009ed414b2da08b83893fda9cf6f03c4d
cbc45b634c98f4cc6ad3d2312d9f0be9b4713766
6ef861917f1d2d93bc08c9bf4d1ba6e10120063b
e2982c9a259674bc8a60b9dc51bc73f896b30fb7
5ccb92b0d792bf83bcfce07a5c83945a17c3081e
14c2d75cd4aa276d098c2b388f30a0d4c8b5b117
132b3c9a5a28009ea0f89cd9fb894369c2fb19bf
f119edf7375d3c4f00b07fce5da609f1e01d645a
e2678464fb2827a4781e59ce9d2023e331d4abed
dd2650b5c85cd1ecf7c48c94ec80f57422707033
13f3c6579ef4b63a59d2426e5e21ebae982e6bfc
bc7bdb7ea87843e9d8f07848208889017cce650d
729d05e0bb3b889b31ac8eacd09c0fe8e5673587
dee6739bb7afbd8620ed8f4450666a7173da3da3
b8b95e039f43ffd88f6086f85d623614698ae5ff
c0daef8ba38da227e508b59bcb9c4e36e09cf37c
679b19c52b5099c04d612b07c8a437b356f88d1c
1f02233884eb894764ac4a4344dce912404a06ba
258e16d7c19338eacef9e74f239e3c032b45ed2e
d8ccabce2f154c8fc5e2043909f265681f981ca9
4afae2318a6335a2e50676c9d122303bc00a4c73
4d1b97375ec67ac9cbae8e740bab0f25c2336606
5ec5914bdb5863a0f0c99b5fbd62e72087f936c0
deb12117abf22fabf75cd423c9a269f0da346285
2f364188e13e71f2d61cd0c051b1ba44f8c561a8
57713f321b20d3eae651600734cadba83093c1be
428f6e3fc3f4c6570e6eaaaf44f252fd66a33e13
1bb8466a573766ea4e05fd4a41eac9afb2589ec0
fd2725c67aa461bee7a198294479bb1fdb586cfa
3a31c9f5d5e982cc208914fe811c65e5cfc2e70b
46615dccad2947ffe4b0906d932215fa9539a86b
53639146460f5f65b388c482a811023da0889f6d
dded1e9f4efcb4cca896e49ce098bb6425f38668
d783fa605045808feb477b6214f05292bed2590b
ab20b597961079dd6765d7cd9b6692446a40a8d3
fdabf9cc349d98a5c4cf582c3fca3e6ab4e96b16
d49529b807c7157d874c0e9365450f39f78d581e
d53ad5bda6544d048f86cd6e465e67d44586cc4f
4bfc91178d4dea7c530a29df82fc037cabd285fc
1639129d933ea1f16d82037184cb0a2ebada07f4
fa7fba52ade4838203d7dab0e745c2457f130535
1a715f8edc581ba5368d089978c39711849c3b59
fbb8384ea168efc31b354715816045dff8f12fbb
0275ee49c32d8c65478d62e5f6e607c9e5df299a
5152f228d5f6a95da625bb08e06ad27ce685555f
68388b47cd4b2906800e9d9e9a30c320693ea138
4bf0397de2b010a9d4eecbbbee58672ee5f24136
3b341e753b92e829ee9d20a2a2c966d45e990b69
13c59881293adda2f8ff1b1f1593daabfe3175da
ed52b54eb93ad64145e155128224b905783d0e44
149308b47d7e92213ab47bb9b0743c44a9793f12
6a05a20675ca4da42009b3248323736d50f8f27e
73580c29460e5a2de8014de897f036f2a3840146
7dd2da283541b263ea42cc005d90e6e94cb65fea
8ca11378b705e25cce89348a310c37dc9700791d
31f2bc0cc82171d963e4e5ace12f6d2466d4202f
b24cf69124ea2421a2f9fe13a643e43974fd77f0
bff4ab7b92c741825a1c3f33cd6d91fbfcd0abb1
50417331b61ee7e6d175d8638b66044b34183cc9
9171a5a5c90d3e9d8757c5a7ca0ba3b150a84b83
3422952230732c763551669b3a017aabffdb7402
66a4bcd73bdb7342b28da925c86a247559f9d18f
b23faae8255decd29e868fde00ae8ac0467ce2d6
a3871e41c6bcfa3f6de89c4cc96191800bac9ca5
6e61d5e5f294292e187efbbf34d65a45a2c719e7
02bdf82dbc37e19a0814fc6cdd1852abe4bbebcb
c99237be83bed9a7a3e2e0117512269217c3fb76
bc96101aa81e9137b4ebe8b70b1bb2c0e6d157c6
d094a2678b4a759edea67704d6fd5036bbc8aa1f
8b462c478f96710b490b957c273ab121ef455022
481cf8bcb0766c65575887c1966e84d05ed4c412
e89ff1e072eebb261f3a3546f19c41b457dac004
d5513eab289bea0a80e656e15d1da4c29b19472f
e3bf6b6a600929e44044333dc06b1d0db72ec542
a06da3e31251834cf7ac00d656c9ce3c02d5d7bb
151420a8b6269ebd8187aab297d0fcee1ca76998
6272af4ce1eba7cb324e7a8adaf7279e0b11a2dd
0d43394ab6b3b252bdd5de4ad6f80ac386268e52
10dfcbfd6b6778e26baa0839426289975612b896
2464f81dad673fbf3a0231e4f671fcbb42c75875
61d276a6cb3ecdcb9fe87ea96a5642ac2d2dba53
4f6418cce313498aeb26dac03d4d5335e043d2b5
5502ef75542c8f80de940010640e3f4e3730a7f0
cb08bb5b98637119107a86fad227c45393a9bdf4
337b2312c5cc375ad7c69751bd1ae2c6dfc4d482
efe623b4900e0c0d72c069e103aa0f83563d17b4
59a8f855cd36deab26b1f3001c78438e85459b32
956ae1fec59bc63821807efcdb5c2517aced4952
a895af12bb0a0bc96f75bce1c4f3db9946347e88
265490728a0664148db0bdacf6237cfce0a02412
fd1cb2362dbf0a9cdf3b0e8e593fd7afb2e6132e
fe320f71aa8eb49e8b02cf6d84cc53b2df6df0a9
d28bd330ac6dea838cd3ac87c2cf618d27318694
1c78759b09a53cc0150b56819e8cb264f04c4fd3
7ff2ce8d5068714438161e40c799cbd4919d7dcf
49afe5fe455c9122c1d2bea90f9e75512a1ed071
248ae700b80d7a75f5f4971f2cd73e2357eac6e1
12a8cc487859a52560ae49820d070008d2b104d0
9bd6def607c2affdada8c0abe338f66c34450d31
4ed396a4a44e1114265011ffbe7f26a933851b3c
91a775fa2fb3598446a2d1d1bab6c3a8ec5fcc54
143f89fbf934c60490de11d3703a7bda129a033f
52c75a0ec67f8b32abab5d4b1d56e01e10a9931b
ac249ad21da31d2c298d3a44e22c1db3961f9dac
aaf6f07364b8d2f32a7b7271da3854b45add8311
49a393b14484d9156c776a223a103b08a4c2fa7f
fbe099606f205114e3047e0292a2975611767447
810543210433bb1b58ed3ef4fc023245856d6d97
6a7827a6726e4862a81c3f05f00d2bf167443a8f
880f04f83cc50510fb3dbdcfcce5d0a460832897
be49e29e7b48d2ca44cd80c67100c416d77d9492
2904917408f5f24d3337e90cfbe85f38a159655b
a60f319a9898745023b9f8841e293900f88f4907
4e8eec9c1b8328df59a884dfdac66f1819c5307b
eb03b6c5e70534430c6e0fcc78d968d5f7929af6
f3dce4f78e6868b7cf31e211e29d5c11a0b7d5af
f164b4427007414b77bb77babba82111435fccb5
41d1978399b0ce9865c1aeaa665c46e5f1539906
fef490df9254b66074cd06568f261aa84502443b
16eb6bfea6bcaee6b84769a8bc2554dc284f7d05
71e2892ce6c3c2e9a7d4386867f14335226dcdfd
3aab6fd36d73aee1dc33c1d4e051ed1b6c09bca1
1761b59e700a7b5c1c639b931975a799f6642a58
80627c492e1dd3e804c761e2fc4e9f8b0ecea2b2
ee9beee0be6116a27451270fd71f466b917ecf77
6edbe6ff5925f13ca40d194fa25d1a886feee6a5
b86907c87de715c6bc898ae8a686b6d8cc5c2213
f5167bcfcf7e8eec3027f32ca9b0c0876c58c3d2
c2e3b2d8c040f06d356d536c2cb85854439bfb1c
3c03fb83582dcc2ed9a2f199f3a320d27c9066eb
4c61f32441f36983040188c1922cde50b39ea048
d53a5217f3b247462887762ef303508a3e2b3c93
ae2ceee73ef3d748e48ba9ba024926383a33298d
6f532cd0ba5b5d31c7cda3ad63d665997c4e6a4e
0244cf824ca367353af7e5e3a1b65d1b67674668
f6758900ff107948720b9f85b9250997f250986d
e96f0e9a29019e18a7ec9aba47be3e1bb45e5f23
15d471d54ac0fbb55e6569f30ebc2f02b9f6895f
a26b08d3dc753fd08a0f93d0ae78ea39939aaa5e
ebd42ba6f8818de30a5d4a29fcaa1267bf5adaf4
ebd8c85cad4a9641b68aade1f38a6687a62bd8b1
e3e704993b74970192f2267e66e372d5adb5fdef
0d16f3991d9bda5840f3031d85b21345b2c079c5
d6f4f963b42f67534175b3ab24856f7365b0daef
6afaf3f62cd826af85a1f83400ce8c45e3444b85
ee4553ead730f875a15c9452a009f62aadb480d7
cf0bf2e682b469157d15c97e65f97d93553dafe4
90a9f51b99e95c1bc4f77592b9c37ae8e8d336ef
c7df4da111eb0455c80f142efa9ba46858e6acdf
beb11247445c93d323fc05fad34049147e1f91e6
312e3021001835cc0d308dd40451097544627692
fd2205df350c12dbf122a521d15e31a5c3098e21
b997ad9d88399704a3a8458c2aa24f75de54f792
7bc492bc01cb948f319485d8c7d669c560d850eb
e68f61f17501a419f8215e9c8b878c8cc09427c6
714e2cd17201351f5629668026172256eea82d09
9be95b04809ac6bea28736f9a087683f98cbabfb
1514c1be5ac591a6149479a06350248b2d04e392
e2a810bdb7a7877247003beb3aab3a1c7c355fbe
0b59489fafef2ce3fd70f5e8ccf7091c4c44130c
a057cc5857aba1e56b6cccfdba43427ec5db9083
44b8e9076bdff96f23d5721d00203c75173fbfa8
62e97a0e29b46af0f6566f7932608462295527bf
e6d3bb074ec75a45b8b196b2f08355a1ec158ed4
0af46cc569f253be1926cc702ac0dedc4072d68d
1b1d3c4e244da0d8064877c1cde46aec168d7abb
b3f462ad5874c26e36cfe4bac22ae0083e9752a8
b550199eba6b22f30aedba51c9543a9aa6227d72
b432d088497ab56f82b5fd12f7bfdf593ef31070
c976b72bce6ade36440f6d3b0ba57451403037e0
93e2f725383b3e1c249366b2ad4da33cec895862
779b7a5b7680c8a5e5db76c95364fb52911a8dfb
e97e690f04006eba8ff67c65c5f8c1d12bc17ea9
1b75dd69454b5d3c1bb16c451a213361041805be
fb5e5090827a4ff55c8b0b92f4c3eb4441f8eadb
f3dfc7f1e4b49838d5c0e8ec0de4290361739ae7
b0b918e1b5697967241a3674da8cc0769a98bc5b
86200528028092304ce34e3ce44ff8d808e08baf
451e9a070762da76b9d3eff3f9a75b1f7cefe447
8936f6c6441508d8e078f1aff53ab84da35080f6
97b456cbba7890d2c008cb5ddc252d8d496e02ca
ef462e9ccba59afee1638ab343d5d0ad4f56f500
1f99f7385ed2b5b05a293513ae298c881300ccd4
3a8389fc05640bbb3343c77335a81d853c82a288
544d51e41ad591d65cd269cb1c0ac897e66dffe5
2a48fb9c62592f9399e67eaed24a0d187856f74b
99999063c0795efb07a49892b38b88527223c9dd
bfc57a6f52b3165f3ad844793d1d27eed3eee2e2
b09872f91cb15cbe80d8f32b9fe8600a93b5bdde
a9e978f4252fbb980cb4b2f110304507b2d91333
50c310a053cd1438bfdf282cd4a10fb7c5745822
2829752b68e3ee82f130b72d1bbbfa97a14afacd
b7c4536e51d270c19662134037f3e4950cd78ad8
ca242a405352de7cbaf82e432198412140871e8c
0be6119d1960ed7ec9482cfd4c87a69f8fbae81a
22a517bed62df050689a4891dd85df3fbface6bd
275c4e245e378fc77a8258847d4b055e0a2eaaf3
501b33c63a94237fac16146917c8c41520be792d
c8d277edf0fa9eb6db0e01f2245062c90af4845f
8978c9cd974f3f8e53bdb53d06d8fb208d80fb6a
73756b7139b310743bdf87d55a26234cc9b9d5c7
92e40c58eefa55db114de3cebdbb35455940bec2
dfeea34612569ec2a4d1f616278c80d405fad689
3a349021f74839293e7ecb1f4f293f9657fb6378
e1f4c848b52494a5739a8b15626ebaa4af04b656
e7f46e76eee5a95062ae569fb2ee7ad94aa36315
30456433631fc9c6b548f003e2db0b37d33f16d9
3aae2812cd7600bc880f2f182b6ac466fb7c1ba8
8e37c06dc3619d75526c7094f81a633a292dad7c
fce98b32b3d3251b41e05acc6e21647f448b9984
4ca36bf18e48e60fa829c027b88dca0c58394252
78e5c68ec2ff474fefc489101f8db135a3000d94
13551058e4bc1354504e3214d03902082d223b72
72a704008417c0625b11a5618d2d0f50f0b39e70
fa681bb760517ac290634d9716c253f1f78e27bd
1405a2224616b39db21334ce41c0b0715d685a95
26d3c533169ed260c04bf07fd29516aad6d56f21
04d8589d6e50c77d0cc0690c24c79d8872bb4d21
e8d1551b590dd67f53fbe10cb92446d96f415403
5058dc3e2308ddafc7923e82251d8ed823f6b05d
03ed99ca416d8574147cc0bf27b26db102db7e78
548925e3f50ae90cdd8180d072094c2b35d03e86
c9d91f85a0f88e0ce6050c0bd8565fd0f4a797f1
a7ba45676e6b2a9747a487b3e5b85357f6efc471
ca5b7639b00ce5a489b88a3d2de091a0bcbfd35f
06c4e4ea19b50e71a4a5b91b15a49e7fbfe2c6be
cff9e4592976bcf8c4bd562ef426519fb0597525
1862ad282cdd112911d0d74cd29888170878512c
2becf9a4fc734f34cfd046e92c2a9406d7d16fd5
0c493467259dc77db9a35a400c6bdfeab317c2d9
29a550097f669222969e7ba1509964143f6a49eb
5a1bf7375e7b7559066c056fac1ffafa3f128057
9d0c8f578d30e7f2dbf397196605bb7b3e82b135
97909831918b691253c7e7e3f581a9274945b592
f3549dd8b7a0e70fa3e787afee76322d45843f58
348e2c7f824bfe6293cebe321cc7a542c573c341
f16c5beaa0090fc28a04db3fc6f75f2eadee8230
4078ad96fccc54dab79cf73617b038d247706275
eb703b8b3ed06a802b0b28ffde986f3d58ab42bc
cd03702635c495e3cba8040eb6114212ade35ff6
13329999f68f951dfcb662534279a18a5ea7eefe
27d4b82c2c8205ce7bcd4cf6b5fedc5767e53c98
688dbf251ab38d6a119146947c2330b8145176ec
916174a5f8ae9b39ad4097196a5a9eb3544c4577
717c45ca05c4c1a144c5aa760e42e32c9a9657ee
6baee568d1cc69f1a0c6c88c282f716649fcfdbb
5e1f8b1f41136cb8ef8ef305265b7878cfccdf33
439242b4f114e545b03647e7ecfe6521eb39d88b
ce7d08be11e84996f17ee75d80acfc9c18fd9521
ecd526b92476a1ecd464e14b32d3f6f5a8dee370
e23699402c773d821642763a90fe7a0e5881f6e0
1d5953e23d46295ea421a2f3caa3d7519c7c9ad3
23581db7738068e9b3bd1a79d3599e5d866668d6
8e153f0ced31ed0d6f270a9e3a24941134622d31
eeea071cc12553e04115169a2da3a1ca4b9c0b8d
25fbaa0ca9d4a2118a41e8ec70ca76271d7a4673
56a3580d096866d0f9e03394435ff20f545b678a
8bd006bfe646b9220e3b0849af3ac834d7053ad3
1fda80b01841c9fe1a8c26b5f0cefc5ca38be5a1
1f2d476b82b369e2413e99fae798ff53bc049cd8
b7de8a4ff2436963cc2fccb896d38e6f1682d4f6
0a4a16b3b8c2ae9c11d351be6e8f6d8d7dee8c9a
7eca706292bfcb3b10d1d9aa69d6af6fb57841a9
b7f6277adeed3800fcfbce79bdde891ff443c393
282c360158a5f71facc84dcb485160cee50de843
0c2209fdd53ea69fe096c8f435b9c604da0b6f8e
d651419dd367e09901d387e422598f57745f191a
ca59e7463697fc4fd169d5d9cc3dcd4c320882b2
b2dd715d6f90d40fdfe4dc8a7abf213da243bddb
b3fa5d75555ce7926fe82566dcb907fc127cecd8
66da5157afb153dc0d00c79098ce9affaf766cb3
fc91815edb852b52cb194ae5193d7b59d1c6b007
82a32fe337a996222573e9595a08d484c23db9c2
6d8bae654a681af44e9e54c7317fd87bf5744ef9
fee2b8f29efa7e045373c45000f88620e9e76147
ae6d99de14904c19464369b570bda9b6c2155ae7
b6709448c9c4aebf9ddae3b1416e9814c34878af
c59926d791cf4269964d9c06841550ddbac8c034
ddae888ba69c8871ae417ed092d1f6d2af940e68
9f9e14237e5d071bc2848e14ade913da57209fb7
b4f27b3873661568597f56caefe9b45b1eb6e0e2
51bb60ab54cca6564fe6043109ab6c67dbaf330c
c9ed0f45ec1ddda98294043fd4af548998b3fbca
844f9aee6c27298f5eede01863b19a0b68540968
2ffda878674262c2a1dd65bb6d80d433da607334
88b37f51ab299b8ccd9229289df9c9ba1f54d6eb
4bced70db6be17945d22b3978812616d2271e058
6e5ac42605302b7adfd154f77a131c32d8db6e8d
563a879272b9dcc0a522e4bb2449970c9cc2978c
b54fe1176727a28afc32625346543f53c2177ff3
9a21f8d21e65af807125890807672ed43a15cf9d
3cd23ad1e18e0879b2a9b0a218672e18128e5285
bb225b00b50a6fa0126001ae9dd5e76ee7bda30a
d36948666946f1f2a43b6c78b6f56202a31240ed
171246cfd56945fca2c17cfda0c4b82419ed93f8
73b3cb7b62919673779f07b287164610c6c1c25d
3e672e64326e65e14ed2eca5843693e1af90fc80
6849801512a115d66d0288fac900208b179784ad
fca77eff0117bb18f193348bc8a0cf189b948ba8
dd7100f03ad71d4563c397d9706317a563c3367d
5f84369a60d09246b8a1410433f4ee04293da90a
c83d648bad30737bc2c53c42d552b8ae2f56b74c
89eb54dd965283e2f50ee720b292121104a3db4c
e192714619d5460913456bd8506c9ad482e7fa22
96f6fce02289760fcd7c30dc7443140a99445381
14d3b1ff18f74a8d0bd6f1203b5c4c279666f7d5

## Appendix B: session-link commits (20, all refs, full SHA)

cb08bb5b98637119107a86fad227c45393a9bdf4
337b2312c5cc375ad7c69751bd1ae2c6dfc4d482
efe623b4900e0c0d72c069e103aa0f83563d17b4
c9d91f85a0f88e0ce6050c0bd8565fd0f4a797f1
a7ba45676e6b2a9747a487b3e5b85357f6efc471
ca5b7639b00ce5a489b88a3d2de091a0bcbfd35f
06c4e4ea19b50e71a4a5b91b15a49e7fbfe2c6be
cff9e4592976bcf8c4bd562ef426519fb0597525
13329999f68f951dfcb662534279a18a5ea7eefe
27d4b82c2c8205ce7bcd4cf6b5fedc5767e53c98
688dbf251ab38d6a119146947c2330b8145176ec
916174a5f8ae9b39ad4097196a5a9eb3544c4577
717c45ca05c4c1a144c5aa760e42e32c9a9657ee
6baee568d1cc69f1a0c6c88c282f716649fcfdbb
5e1f8b1f41136cb8ef8ef305265b7878cfccdf33
439242b4f114e545b03647e7ecfe6521eb39d88b
9f9e14237e5d071bc2848e14ade913da57209fb7
4bced70db6be17945d22b3978812616d2271e058
6e5ac42605302b7adfd154f77a131c32d8db6e8d
563a879272b9dcc0a522e4bb2449970c9cc2978c

## 6. Owner disposition (WORKFLOW §7.1, Formal)

Owner accepted the Formal proof reuse from `28bd0e3` for the exact base `f923993`. Basis: the formal input hash is identical at both SHAs (`f7cda67bffd286221559bfafd9eb91848fcf88a57ab8d981a2186a028d82e67b`, from `scripts/ci/inputs_hash.py --rev <rev> formal`). The proof is Nightly Formal run `48371952626` (success) on `28bd0e3`. No Formal run was dispatched on `f923993`.
