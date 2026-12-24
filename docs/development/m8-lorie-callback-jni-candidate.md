# M8-10C1 — Real Lorie callback JNI scope candidate

Base: 045b6648e0124810b7bfe69f9619d5ffcc57fba5 (26/26 PR workflows green).
10A actual ARM64 activity.cpp object and 10B real ARM64 static-runtime
libXlorie.so link both passed. This adds a separate isolated source transform
and complete ARM64 link gate; PR #21 remains draft.

Actual callback code in pinned activity.cpp changes:
- Capture JavaVM during construction and acquire current-thread JNIEnv via
  the previously validated ScopedAndroidCallbackEnv. Existing attachments
  are borrowed; only attachments created by the scope are detached.
- Refuse entry on unavailable env or pre-existing exception; do not clear
  exceptions owned by other JNI callers.
- Each of the seven event branches runs in a bounded local-reference frame.
  Check null/pending exceptions after JNI calls. Clear only callback-created
  exceptions on the failure path, then disconnect without Java notification.
- Clipboard payload cleanup is scoped with unique_ptr; do not log clipboard
  content. A short read fails closed; stream reassembly is not established.
- Replace recursive xcallback hangup error handling with one disconnect path.
  Preserve non-JNI shared-state/buffer branches exactly for separate review.

This is **not** callback ownership or runtime acceptance. The original raw
LorieViewResources* looper userdata, platform thread-local removal,
connection FD/renderer races, destructor's retained constructor env, JNI
global-ref retirement, Java reentry, and worker join remain blocked.
No loading, APK packaging, binary upload, phone operations or production
changes. A return-zero on unavailable env removes callback admission but
does not establish FD retirement. The next subcheckpoint must implement
owned-looper callback context and lifetime, including retry-safe teardown,
before this candidate can be executed.

Acceptance: exact seven event branches, source rejection controls, successful
real ARM64 link including retained root, ELF runtime/dependency checks,
unchanged JNI_OnLoad denial, and main CI. The object/link-only prior
workflows remain intact.
