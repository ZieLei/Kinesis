// Lets a page open another admin tab (and a section within Settings)
// without passing callbacks through every component.

const EVENT = "kinesis:navigate";

let pendingSettingsSection: string | null = null;

/** Switch to `tab`; for Settings, scroll to `section` once it has loaded. */
export function openTab(tab: string, section?: string): void {
  pendingSettingsSection = section ?? null;
  window.dispatchEvent(new CustomEvent<string>(EVENT, { detail: tab }));
}

/** For App: call `onTab` whenever a page asks to switch tabs. */
export function onOpenTab(onTab: (tab: string) => void): () => void {
  const listener = (event: Event) => onTab((event as CustomEvent<string>).detail);
  window.addEventListener(EVENT, listener);
  return () => window.removeEventListener(EVENT, listener);
}

/** For Settings: the section to show, if a page asked for one (read once). */
export function takePendingSettingsSection(): string | null {
  const section = pendingSettingsSection;
  pendingSettingsSection = null;
  return section;
}
