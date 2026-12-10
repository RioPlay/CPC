# CPC Conformance Requirements

## Canonical interchange reader MUST
- require the v1 envelope in [§3.2](SPEC.md#32-reader-acceptance);
- parse exactly one CPC block and reject explicit unsupported wire versions;
- strict-decode Base64 after removing allowed whitespace;
- require a matching payload SHA-256 before decompressing;
- decompress XZ/LZMA2;
- parse TAR;
- validate all member paths before publication;
- reject duplicate member paths;
- reject unsupported member types;
- enforce resource ceilings;
- recover exact regular-file bytes;
- preserve empty directories where represented;
- verify the internal state and manifest;
- fail closed.

## Writer MUST
- emit canonical CPC header grammar;
- emit UTF-8 Markdown with LF;
- use standard Base64;
- use XZ/LZMA2;
- produce a safe TAR;
- normalize nonessential metadata;
- deterministically order members;
- preserve file bytes;
- reject unsupported portable names/types;
- verify its own generated capsule before success.

## Lifecycle implementation MUST additionally
- unpack into staging;
- atomically publish where practical;
- refuse silent overwrite;
- repack a fresh archive;
- preserve content ID when repack preserves archived paths, types, executable flags and file bytes;
- compare actual filesystem bytes/types against capsule state;
- work without a sidecar, with optional state for settings the filesystem cannot retain.

## Optional basic restoration

Basic readers MUST retain transport, version, and archive-safety checks.
They MUST report an envelope problem, a missing, ambiguous or mismatched
hash, and any metadata audit failure. They MUST keep unverified state from
controlling extraction paths. A matching hash establishes payload consistency
with the supplied digest. See the [shared acceptance cases](TEST_VECTOR.md).

## Recommended status vocabulary

```text
PASS
FAIL
UNKNOWN
```

Suggested stable machine error codes:

```text
NOT_CPC
UNSUPPORTED_CPC
INVALID_HEADER
INVALID_MARKERS
BAD_BASE64
HASH_MISMATCH
DECOMPRESSION_FAILED
BAD_TAR
UNSAFE_PATH
DUPLICATE_MEMBER
UNSUPPORTED_MEMBER_TYPE
RESOURCE_LIMIT
DEST_EXISTS
SOURCE_CHANGED
MANIFEST_MISMATCH
CONTENT_MISMATCH
```
