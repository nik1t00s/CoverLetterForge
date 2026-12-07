export interface Preferences {
  endpoint: string;
  generation_model: string;
  match_model: string;
  require_check: boolean;
  threshold: number;
  theme: "light" | "dark";
}
export interface Row {
  id: string;
  title: string;
  status: string;
  percent: number | null;
  decision?: "MATCH" | "RESERVE" | "REVIEW" | "REJECT" | null;
  created: string;
  url: string;
}
export interface Detail extends Row {
  vacancy: string;
  match: string;
  letter: string;
  partial_match: string;
  partial_letter: string;
  error: string;
  letter_review?: string;
  letter_warning?: string;
  assessment_version?: string;
  settings?: Preferences;
}
export interface State {
  revision: number;
  preferences: Preferences;
  context: { resume: string; interview: string };
  draft: string;
  items: Row[];
  detail: Detail | null;
  models: string[];
  busy: boolean;
  operation: string;
  active: string | null;
  message: string;
  warning: string;
  blocked: boolean;
  legacy_available: boolean;
  imported: boolean;
}
type Params = Record<string, unknown>;
export interface API {
  dirty(value: boolean): Promise<boolean>;
  bootstrap(p?: Params): Promise<State>;
  select(p: Params): Promise<State>;
  preferences(p: Params): Promise<State>;
  draft(p: Params): Promise<State>;
  context(p: Params): Promise<State>;
  add(p: Params): Promise<State>;
  remove(p: Params): Promise<State>;
  clear_library(p: { confirmed: true }): Promise<State>;
  retry(p: Params): Promise<State>;
  models(p?: Params): Promise<State>;
  start(p: Params): Promise<State>;
  queue(p?: Params): Promise<State>;
  legacy(p?: Params): Promise<State>;
  links(p: Params): Promise<State>;
  chrome(p?: Params): Promise<State>;
  cancel(p?: Params): Promise<State>;
  recover(p?: Params): Promise<State>;
  openVacancy(id: string): Promise<boolean>;
  copy(id: string, kind: string): Promise<boolean>;
  export(id: string, kind: string): Promise<string | null>;
  onState(fn: (s: State) => void): () => void;
  onError(fn: (error: string) => void): () => void;
}
declare global {
  interface Window {
    coverforge: API;
  }
}
