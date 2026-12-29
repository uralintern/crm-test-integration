import client from "../../../api/client";

type Person = { id: number; name: string };
type Base = {
  id: number;
  version: number;
  title: string;
  description: string;
  start_date: string | null;
  end_date: string | null;
  position: number;
  permissions: { can_edit: boolean; can_delete: boolean; can_complete?: boolean };
};
export type Task = Base & {
  team_id: number;
  block_id: number;
  executor: Person | null;
  on_kanban: boolean;
  status: { type: "new" | "column" | "completed"; title: string; column_id: number | null };
  work_items_done: number;
  work_items_total: number;
};
type Group = Base & { status: "new" | "in_progress" | "completed"; status_title: string };
export type Block = Group & { stage_id: number; responsible: Person | null; tasks: Task[] };
export type Stage = Group & { blocks: Block[] };
export type Row = Stage | Block | Task;
export type Work = Pick<Base, "id" | "version" | "title" | "position"> & { is_done: boolean };
export type Tree = { stages: Stage[]; permissions: { can_create_stage: boolean } };
export type Member = { value: number; label: string };
export const kind = (r: Row) => ("blocks" in r ? "stages" : "tasks" in r ? "blocks" : "tasks");
export const path = (r: Row) => kind(r) + "/" + r.id + "/";
export const label = { stages: "Этап", blocks: "Блок задач", tasks: "Задача" };

export function api<T = unknown>(
  url: string,
  method = "GET",
  body?: unknown,
  key?: string,
  signal?: AbortSignal,
) {
  return client.request<T>(
    "/api/planner/v2/" + url,
    {
      method,
      body,
      signal,
      headers: key ? { "Idempotency-Key": key } : undefined,
    },
    true,
  );
}

export function explain(error: unknown) {
  const e = error as { code?: string; fields?: Record<string, string[]>; message?: string };
  if (e.code === "version_conflict")
    return "Запись уже изменена. Откройте её заново, чтобы увидеть актуальные данные.";
  if (e.fields) return Object.values(e.fields).flat().join(" ");
  if (e.code && e.message) return e.message;
  return "Нет связи с планировщиком. Проверьте подключение и повторите попытку.";
}
