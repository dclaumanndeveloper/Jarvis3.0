import { invoke } from "@tauri-apps/api/core";

export type Capability = {
  name: string;
  state: "disabled" | "ready" | "degraded" | "failed";
  detail: string;
};

export type CoreHealth = {
  status: "ok";
  capabilities: Capability[];
};

export type TurnCreated = {
  id: string;
  status: "received";
};

// The token and URL remain in Rust memory. React only invokes named commands.
export const getCoreHealth = () => invoke<CoreHealth>("core_health");
export const submitTurn = (text: string) => invoke<TurnCreated>("submit_turn", { text });
