# Phase 3 public release · v0.3.0

Source package dated 2026-12-07. Its SHA-256 was verified before export:

`da11c051c85b564b35ff12f2f8b87a327c5da4997be98aaff68a61d4d350d45a`

All 110 manifest payload entries matched their sizes and SHA-256. The public update adds the app, app tests, dependency files, example configuration, and a Demo screenshot to the existing repository. The local archive contains historical deployment identities, so it is retained locally. The public usage document replaces its username and SSH alias with placeholders.

## Recorded M3 acceptance

The 2026-12-05 report records AC-1 through AC-10 accepted. Native approval interruption survived service restart. Incorrect approval digests and repeated approval submissions returned HTTP 409. One approved container start had dispatch_count=1 and three subsequent HTTP 200 checks. Two read-only deepseek-flash tasks used three returned requests and 3,400 tokens.

This publication performs local checks only. Historical Ubuntu deployment and model outcomes are reported from the supplied release. The screenshot is from local Demo mode.

## Integrity and historical inputs

Four v1 fixtures from the release package are included so legacy offline tests can import their original entry point and read archived model results. Historical integration defaults in those files are provenance for offline replay. Real environment configuration is supplied separately.

The original v1 freeze manifests and evaluated archives remain historical evidence. Current application documents and public README files have newer byte hashes. Original package validation is preserved beside this document under `releases/`. It records tests using the existing local environment.

Public export regression on 2026-12-07 passed **160 tests and 291 subtests** in 37.31 seconds, with two dependency deprecation warnings, using the existing project venv. [Validation record](releases/phase3-public-validation.json)
