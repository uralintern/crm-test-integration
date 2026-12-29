import { useRef, useState } from "react";
import { Button, Input, Select, Popover, Popconfirm, Switch, Dropdown } from "antd";
import {
  ArrowDownOutlined,
  ArrowUpOutlined,
  CheckOutlined,
  CloseOutlined,
  DeleteOutlined,
  EditOutlined,
  PlusOutlined,
  RightOutlined,
} from "@ant-design/icons";
import { api, kind, label, path, type Member, type Row } from "./api";

export type Mutate = (action: () => Promise<unknown>) => Promise<boolean>;
type Props = {
  rows: Row[];
  members: Member[];
  root: string;
  busy: boolean;
  create: boolean;
  filtered: boolean;
  mutate: Mutate;
  edit: (r: Row) => void;
  move?: (r: Row) => void;
};
const date = (d: string | null) => (d ? d.slice(2).split("-").reverse().join(".") : "");
const titles = [
  "Название",
  "Тип",
  "Ответственный",
  "Исполнитель",
  "Начало",
  "Окончание",
  "Канбан",
  "Статус",
  "",
];
export function Badge({ row }: { row: Row }) {
  const task = "block_id" in row;
  return (
    <span className={"bv-chip " + (task ? row.status.type : row.status)}>
      {task ? row.status.title : row.status_title}
    </span>
  );
}
export function DeleteRow({
  row,
  busy,
  remove,
}: {
  row: Row;
  busy: boolean;
  remove: () => Promise<unknown>;
}) {
  return (
    row.permissions.can_delete && (
      <Popconfirm
        title={"Удалить «" + row.title + "»?"}
        okText="Удалить"
        cancelText="Отмена"
        description={"block_id" in row ? "Работы этой задачи также будут удалены." : undefined}
        onConfirm={remove}
      >
        <Button type="text" disabled={busy} icon={<DeleteOutlined />} aria-label={"Удалить " + row.title} />
      </Popconfirm>
    )
  );
}

export default function Grid({ rows, members, root, busy, create, filtered, mutate, edit, move }: Props) {
  const [closed, setClosed] = useState(new Set<string>());
  const [draft, setDraft] = useState<{ url: string; title: string; key: string }>();
  type Field = "title" | "executor_id" | "responsible_id" | "start_date" | "end_date";
  const [cell, setCell] = useState<{ id: string; field: Field; value: string; version: number }>();
  function quick(row: Row, field: Field, initial: string, content: React.ReactNode) {
    if (!row.permissions.can_edit || draft) return content;
    const id = path(row);
    const open = cell?.id === id && cell.field === field;
    const value = open ? cell.value : initial;
    const person = field.endsWith("_id");
    const title = field === "title";
    const caption = {
      title: "Название",
      executor_id: "Исполнитель",
      responsible_id: "Ответственный",
      start_date: "Начало",
      end_date: "Окончание",
    }[field];
    const change = (v: string) =>
      setCell({ id, field, value: v, version: open ? cell.version : row.version });
    const save = async () => {
      if (!open || (title && !value.trim())) return;
      const next = person ? Number(value) || null : value.trim() || null;
      if (await mutate(() => api(id, "PATCH", { version: cell.version, [field]: next }))) setCell(undefined);
    };
    return (
      <span className="bv-cell">
        {content}
        <Popover
          trigger="click"
          open={open}
          title={caption}
          onOpenChange={(v) => (v ? change(initial) : setCell(undefined))}
          content={
            <div className="bv-line">
              {person ? (
                <Select
                  allowClear
                  placeholder="Не назначен"
                  options={members}
                  value={Number(value) || undefined}
                  onChange={(v) => change(String(v || ""))}
                />
              ) : (
                <Input
                  autoFocus
                  type={title ? "text" : "date"}
                  maxLength={255}
                  aria-label={caption}
                  style={{ width: 180 }}
                  value={value}
                  onChange={(e) => change(e.target.value)}
                  onPressEnter={save}
                />
              )}
              <Button
                type="primary"
                icon={<CheckOutlined />}
                aria-label="Применить изменение"
                disabled={busy || (title && !value.trim())}
                onClick={save}
              />
            </div>
          }
        >
          <button className="bv-pencil" aria-label={"Изменить поле «" + caption + "» — " + row.title}>
            <EditOutlined />
          </button>
        </Popover>
      </span>
    );
  }
  const [sort, setSort] = useState(0);
  const dragged = useRef<Row | null>(null);
  const [target, setTarget] = useState("");
  const canMove = !!move && !busy && !filtered && !draft && !sort;
  const blocks = rows.flatMap((r) => ("blocks" in r ? r.blocks : []));
  function dropPosition(row: Row) {
    const source = dragged.current;
    if (!source || source === row || !canMove) return;
    if ("block_id" in source) {
      if ("tasks" in row && row.status !== "completed" && row.id !== source.block_id)
        return { parent_id: row.id, position: row.tasks.length };
      if ("block_id" in row && blocks.find((b) => b.id === row.block_id)?.status !== "completed")
        return { parent_id: row.block_id, position: row.position };
    }
    if ("tasks" in source && "tasks" in row && source.stage_id === row.stage_id)
      return { parent_id: row.stage_id, position: row.position };
  }
  function add(url: string, depth: number, parent?: string) {
    if (!create || filtered) return null;
    const type = url.endsWith("tasks/") ? "Задача" : url.endsWith("blocks/") ? "Блок задач" : "Этап";
    const caption =
      type === "Задача" ? "Добавить задачу" : type === "Этап" ? "Создать этап" : "Добавить блок задач";
    async function save() {
      if (!draft?.title.trim()) return;
      if (await mutate(() => api(url, "POST", { title: draft.title.trim() }, draft.key))) setDraft(undefined);
    }
    return (
      <tr key={url} className="bv-add">
        {draft?.url === url ? (
          <>
            <td>
              <Input
                autoFocus
                maxLength={255}
                aria-label={caption}
                placeholder="Введите текст…"
                value={draft.title}
                disabled={busy}
                onChange={(e) => setDraft({ url, title: e.target.value, key: crypto.randomUUID() })}
                onPressEnter={save}
                onKeyDown={(e) => {
                  if (e.key === "Escape") setDraft(undefined);
                }}
              />
            </td>
            <td>{type}</td>
            <td colSpan={7}>
              <Button
                type="primary"
                icon={<CheckOutlined />}
                disabled={!draft.title.trim()}
                loading={busy}
                onClick={save}
              >
                Сохранить
              </Button>
              <Button
                type="text"
                icon={<CloseOutlined />}
                disabled={busy}
                onClick={() => setDraft(undefined)}
              >
                Отмена
              </Button>
            </td>
          </>
        ) : (
          <td colSpan={9} style={{ paddingLeft: 10 + depth * 30 }}>
            <button
              disabled={busy || !!draft}
              onClick={() => setDraft({ url, title: "", key: crypto.randomUUID() })}
            >
              <PlusOutlined /> {caption}
            </button>
            {parent && <small> в «{parent}»</small>}
          </td>
        )}
      </tr>
    );
  }
  function render(list: Row[], depth = 0): React.ReactNode {
    const ordered = sort
      ? [...list].sort((a, b) => sort * a.title.localeCompare(b.title, "ru", { numeric: true }))
      : list;
    return ordered.map((row) => {
      const id = path(row);
      const task = "block_id" in row;
      const children = "blocks" in row ? row.blocks : "tasks" in row ? row.tasks : null;
      const open = !closed.has(id);
      const draggable = canMove && row.permissions.can_edit && !("blocks" in row);
      const line = (
        <tr
          key={id}
          className={"bv-" + kind(row) + (target === id ? " bv-target" : "")}
          draggable={draggable}
          onDragStart={(e) => {
            if (!draggable) {
              e.preventDefault();
              return;
            }
            dragged.current = row;
            e.dataTransfer.effectAllowed = "move";
            e.dataTransfer.setData("text/plain", id);
          }}
          onDragEnd={() => {
            dragged.current = null;
            setTarget("");
          }}
          onDragOver={(e) => {
            if (dropPosition(row)) {
              e.preventDefault();
              setTarget(id);
            } else setTarget("");
          }}
          onDrop={(e) => {
            e.preventDefault();
            const source = dragged.current,
              destination = dropPosition(row);
            dragged.current = null;
            setTarget("");
            if (source && destination)
              void mutate(() =>
                api(path(source) + "move/", "POST", { ...destination, version: source.version }),
              );
          }}
        >
          <td style={{ paddingLeft: 12 + depth * 30 }}>
            {children && (
              <button
                className="bv-expand"
                disabled={!!draft}
                aria-expanded={open}
                aria-label={(open ? "Свернуть " : "Развернуть ") + row.title}
                onClick={() => {
                  const next = new Set(closed);
                  if (open) next.add(id);
                  else next.delete(id);
                  setClosed(next);
                }}
              >
                <RightOutlined rotate={open ? 90 : 0} />
              </button>
            )}
            {quick(
              row,
              "title",
              row.title,
              <button
                className="bv-title"
                onClick={() => edit(row)}
                title={
                  task && row.work_items_total
                    ? row.work_items_done + " из " + row.work_items_total + " выполнено"
                    : row.title
                }
              >
                {row.title}
              </button>,
            )}
          </td>
          <td>{label[kind(row)]}</td>
          <td>
            {"responsible" in row &&
              quick(row, "responsible_id", String(row.responsible?.id || ""), row.responsible?.name)}
          </td>
          <td>{task && quick(row, "executor_id", String(row.executor?.id || ""), row.executor?.name)}</td>
          <td>
            {task
              ? quick(row, "start_date", row.start_date || "", date(row.start_date))
              : date(row.start_date)}
          </td>
          <td>
            {task ? quick(row, "end_date", row.end_date || "", date(row.end_date)) : date(row.end_date)}
          </td>
          <td>
            {task && (
              <Switch
                aria-label={"Канбан — " + row.title}
                checked={row.on_kanban}
                disabled={!row.permissions.can_edit || busy || row.status.type === "completed"}
                onChange={(v) => mutate(() => api(id, "PATCH", { version: row.version, on_kanban: v }))}
              />
            )}
          </td>
          <td>
            <Badge row={row} />
          </td>
          <td>
            <DeleteRow
              row={row}
              busy={busy}
              remove={() => mutate(() => api(id + "?version=" + row.version, "DELETE"))}
            />
          </td>
        </tr>
      );
      return [
        draggable ? (
          <Dropdown
            key={id}
            trigger={["contextMenu"]}
            menu={{ items: [{ key: "move", label: "Переместить", onClick: () => move?.(row) }] }}
          >
            {line}
          </Dropdown>
        ) : (
          line
        ),
        children &&
          open && [
            render(children, depth + 1),
            row.status !== "completed" &&
              row.permissions.can_edit &&
              add(id + ("blocks" in row ? "blocks/" : "tasks/"), depth + 1, row.title),
          ],
      ];
    });
  }
  return (
    <div className="bv-scroll">
      <table className="bv-grid">
        <thead>
          <tr>
            {titles.map((h, i) => (
              <th key={h}>
                {i ? (
                  h
                ) : (
                  <button
                    onClick={() => setSort(sort === 0 ? 1 : sort === 1 ? -1 : 0)}
                    title={
                      sort
                        ? "Порядок по названию. Для перетаскивания верните исходный порядок"
                        : "Сортировать по названию"
                    }
                  >
                    Название{" "}
                    {sort === -1 ? (
                      <ArrowUpOutlined />
                    ) : (
                      <ArrowDownOutlined style={{ opacity: sort ? 1 : 0.45 }} />
                    )}
                  </button>
                )}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {render(rows)}
          {add(root, 0)}
        </tbody>
      </table>
    </div>
  );
}
