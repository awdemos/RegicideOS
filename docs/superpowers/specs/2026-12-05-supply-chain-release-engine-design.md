# Supply-Chain Release Engine — Design

**Date:** 2026-12-05
**Status:** Approved for build (flex showcase)

## Intent
Add a zero-trust-flavored supply-chain release engine to RegicideOS that
produces SBOMs (CycloneDX 1.5 + SPDX-2.3), an in-toto/SLSA-style provenance
attestation, and a fail-closed offline verifier, plus property-based tests of
the verifier and a determinism check. Goal: a credible software-supply-chain
flex, not a FedRAMP High certification.

## Goals / Non-goals
- Goals: CycloneDX 1.5 output; in-toto Statement/SLSA v1-style provenance;
  cosign-signed release bundles; offline fail-closed verifier with hypothesis
  property tests; determinism check (re-hash + compare across re-runs).
- Non-goals: real SLSA v1 level 3 hosting (needs a hosted build platform),
  real Sigstore/Rekor tlog verification in the offline verifier (needs network),
  FedRAMP/NIST sign-off (aspirational only, documented as such).

## Components
1. `supply-chain/cyclonedx.py` — CycloneDX 1.5 JSON from Portage /var/db/pkg
   (package name/version, files omitted; metadata-level).
2. `supply-chain/provenance.py` — in-toto Statement wrapping an SLSA v1-style
   provenance predicate (builder, buildType, buildConfig, materials).
3. `supply-chain/sign.py` — wraps cosign signing + attaches attestation.
4. `supply-chain/verify_release.py` — offline verifier CLI: checks artifact
   sha256, provenance structure, CycloneDX structure, cosign signature against
   a local pinned key (--insecure-ignore-tlog). Exit 1 on any failure; no
   network calls.
5. `tests/supply-chain/test_verify.py` — hypothesis tests feeding malformed
   bundles; assert fail-closed (never succeeds open, never unhandled crash).
6. `supply-chain/check_determinism.sh` — hashes artifacts and fails on mismatch.
7. `.github/workflows/supply-chain.yml` — default-deny `permissions: {}`.

## Constraints / honest limits
- Dagger does not provide a host `permissions` block; CI workflow uses
  `permissions: {}`.
- Determinism is verified by re-running the build and comparing hashes, not by
  a mathematical proof; absolute bit-identity across machines is not claimed.
- All outputs are self-generated; this is SLSA-style provenance, not hosted
  SLSA provenance.
