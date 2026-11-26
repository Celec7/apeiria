export type SettingsActionState =
  | "clean"
  | "dirty"
  | "pending"
  | "unknown"
  | "blocked"
  | "observed";

export type SettingsStatusTone =
  | "enabled"
  | "disabled"
  | "modified"
  | "pending"
  | "unknown"
  | "readonly"
  | "default";

export interface SettingsStatusValue {
  label: string;
  tone: SettingsStatusTone;
}

export interface SettingsCard {
  id: string;
  title: string;
  summary?: string;
  icon?: string;
  status?: SettingsStatusValue;
  to?: string;
  href?: string;
}

export interface SettingsGroup {
  title?: string;
  items: SettingsCard[];
}
