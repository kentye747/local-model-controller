# Changelog

## 2.5.4 — 2026-12-14

- Restore remote activity reads without system-wide open-file scans. Check the SSH executable, loopback socket pair and active model before displaying remote candidates.
- Recover a missing remote task title only for the same verified session. Keep ambiguous calls uncertain and clear completed activity.
- Support direct-only monitoring without a gateway warning. Remote probe users should update the standalone script as well as the app.

## 2.5.3

- Derive engine-wide prompt and generation speeds from paired token and processing-time counters when recent rate gauges reset.
- Give the manual response check a bounded 128-token budget and request non-thinking mode on llama.cpp. Only a final OK passes.
- Recognize the DeepSeek Harness desktop process and native configuration, preserve profile-specific restore points and refresh model selectors.
- Match task titles on the originating host, respect custom metadata directories and tolerate up to 500 ms of positive clock skew. Show verified engine idle state separately from probe warnings.
- Protect releases when engine activity is incomplete, prevent ambiguous LM Studio identity matches and reject unknown or oversized loads before idle eviction.

## 2.5.2

- Show current llama.cpp callers from native completion IDs, including default Hermes CLI calls and concurrent remote sessions. Caller identity no longer depends on process flags when native request metadata is available.
- Keep unlabelled/conflicting active requests unknown, and remove completed requests from current activity. Task tooltips include the common completion ID.
- Extend the optional pinned b11840 instrumentation with metadata-only active slot identities. Idle slots never expose the previous request as current.

## 2.5.1

- Attribute completed requests using native completion/task identity instead of model or time proximity.
- Add loopback-only Hermes and DSH request identity adapters and a pinned llama.cpp b11840 metadata instrumentation patch.
- Resolve exact native task titles for display on local and configured remote hosts without retaining conversation content in usage history.
- Preserve unknown/conflicting attribution, legacy counters and existing configuration.

## 2.5.0-preview.1 — 2026-10-28

First public preview, extracted into a clean repository without private development history or runtime data.

- Add English, Simplified Chinese and system language selection; externalize language catalogs.
- Package a standalone local bridge so an unrelated engine is not a startup requirement.
- Make paths, optional TensorFold command contract, local llama.cpp router and remote SSH metadata configurable.
- Default remote monitoring and custom TensorFold integration to off.
- Add first-run empty state, connection-settings entry and unknown-size load protection.
- Preserve native controls, memory protection, numeric history, CSV export, task attribution and profile-aware Hermes leases.
- Distinguish native confirmed-idle gateways from open keep-alive connections.
- Add build documentation, MIT license, third-party notices and automated fixture checks.

Known limits: ad-hoc signed / not notarized; initial downloadable binary is Apple silicon; external app schemas may change; natural remote active-title validation and broad hardware/OS compatibility are not claimed by unit tests; CSV headers remain source-language based in this preview.
