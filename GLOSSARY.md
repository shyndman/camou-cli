# camou-cli

Anti-detect browser automation CLI and daemon for AI agents, powered by CamouBrowser (Camoucat and Camouwolf).

## Language

**Engine**:
The underlying anti-detect browser implementation — either `camoucat` (Firefox-based) or `camouwolf` (Chromium-based).
_Avoid_: Driver, backend

**Browser**:
A running Engine process and its browser context, encapsulating a single fingerprint, cookie jar, proxy configuration, and profile.
_Avoid_: Browser-session, instance, context

**Shared Browser**:
A Browser created explicitly to host multiple peer Tenant Sessions for resource reduction, closing when its last Tenant Session closes.
_Avoid_: Host, host browser, browser pool, share-id

**Session**:
An isolated handle owning a set of Tabs, an active Tab, element refs, navigation history, and an idle timeout inside one Browser.
_Avoid_: Tab group, agent-session

**Standalone Session**:
A Session that owns its Browser exclusively and cannot be joined by other Sessions.
_Avoid_: Browser-owning session, host session

**Tenant Session**:
A Session attached to a Shared Browser that owns its own Tabs, element refs, navigation history, and idle timeout as an equal peer with other Tenant Sessions on that Browser.
_Avoid_: Guest session, shared session, sharing session, tab-group-owning session, hosted session

**Tab**:
A single browser page within a Session.
_Avoid_: Page

**Snapshot**:
The captured ARIA accessibility tree for a **Tab**, annotated with `@ref` handles for interaction commands.
_Avoid_: Aria tree, accessibility tree, DOM snapshot

**Snapshot Diff**:
The unified diff between a **Tab**'s previous and current **Snapshot** on the same document.
_Avoid_: Tree diff, aria diff
