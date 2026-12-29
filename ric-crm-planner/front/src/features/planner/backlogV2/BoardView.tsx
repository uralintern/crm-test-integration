import { useEffect, useRef, useState } from "react";
import { Alert, Button, Dropdown, Input, Modal, Popconfirm, Spin } from "antd";
import {
  CalendarOutlined,
  CheckOutlined,
  HolderOutlined,
  MoreOutlined,
  PlusOutlined,
} from "@ant-design/icons";
import { api, explain, type Member, type Task } from "./api";
import Editor from "./Editor";
import Filters from "./Filters";
import "./board.scss";

type Card = Pick<Task, "id" | "title" | "executor" | "version" | "position" | "start_date" | "end_date"> & {
  block_title: string;
  can_edit: boolean;
  can_complete: boolean;
};
type Column = {
  id: number;
  title: string;
  color: string;
  position: number;
  version: number;
  system_key: string | null;
  can_delete: boolean;
  cards: Card[];
  count: number;
};
type Board = { board_version: number; permissions: { can_manage_columns: boolean }; columns: Column[] };
type Preview = {
  column_id: number;
  version: number;
  membership_version: number;
  task_count: number;
  work_count: number;
  can_delete: boolean;
};
const short = (day: string | null) => day?.slice(5).split("-").reverse().join(".") || "…";
export default function BoardView({ team, members }: { team: number; members: Member[] }) {
  const base = "teams/" + team + "/kanban/";
  const [board, setBoard] = useState<Board>();
  const [q, setQ] = useState<Record<string, string>>({});
  const [tick, setTick] = useState(0);
  const [busy, setBusy] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [editor, setEditor] = useState<{ task: Task; block: string }>();
  const [draft, setDraft] = useState<{ col?: Column; title: string; color: string; key: string }>();
  const [preview, setPreview] = useState<Preview>();
  const drag = useRef<{ card?: Card; col: Column } | undefined>(undefined);
  const lock = useRef(false);
  const query = new URLSearchParams(Object.entries(q).filter(([, v]) => v)).toString();
  const refresh = () => setTick((n) => n + 1);
  useEffect(() => {
    const ctrl = new AbortController();
    setLoading(true);
    api<Board>(base + "?" + query, "GET", undefined, undefined, ctrl.signal)
      .then((data) => {
        if (!ctrl.signal.aborted) setBoard(data);
      })
      .catch((e) => {
        if (!ctrl.signal.aborted) {
          setBoard(undefined);
          setError(explain(e));
        }
      })
      .finally(() => {
        if (!ctrl.signal.aborted) setLoading(false);
      });
    return () => ctrl.abort();
  }, [base, query, tick]);
  async function run(action: () => Promise<unknown>, reload = true) {
    if (lock.current) return;
    lock.current = true;
    setBusy(true);
    setError("");
    try {
      await action();
      if (reload) refresh();
    } catch (e) {
      setError(explain(e));
      setPreview(undefined);
      refresh();
    } finally {
      lock.current = false;
      setBusy(false);
    }
  }
  if (!board)
    return loading ? (
      <Spin />
    ) : (
      <Alert type="error" title={error} action={<Button onClick={refresh}>Повторить</Button>} />
    );
  const { columns, board_version } = board;
  const manage = board.permissions.can_manage_columns;
  const url = (id: number) => base + "columns/" + id + "/";
  function change(card: Card, column_id: number, position?: number) {
    return run(() =>
      api(base + "cards/" + card.id + "/move/", "POST", {
        column_id,
        position,
        version: card.version,
        board_version,
      }),
    );
  }
  function reorder(col: Column, position: number) {
    if (position > 0 && position !== col.position && position < columns.length)
      return run(() => api(url(col.id) + "move/", "POST", { position, version: col.version, board_version }));
  }
  function drop(col: Column, before?: Card) {
    const source = drag.current;
    drag.current = undefined;
    if (!source) return;
    if (!source.card) return reorder(source.col, col.position);
    if (query || source.card === before) return;
    let index = before?.position ?? col.cards.length;
    if (source.col.id === col.id && source.card.position < index) index--;
    if (source.col.id !== col.id || source.card.position !== index) void change(source.card, col.id, index);
  }
  function openColumn(col?: Column) {
    setError("");
    setDraft({ col, title: col?.title || "", color: col?.color || "#BFA8ED", key: crypto.randomUUID() });
  }
  function menu(col: Column) {
    const items = [];
    if (!col.system_key) {
      items.push({ key: "edit", label: "Изменить столбец", onClick: () => openColumn(col) });
      if (col.can_delete)
        items.push({
          key: "remove",
          label: "Удалить столбец",
          danger: true,
          onClick: () =>
            run(async () => setPreview(await api<Preview>(url(col.id) + "deletion-preview/")), false),
        });
    }
    if (col.position > 1)
      items.push({ key: "left", label: "Сдвинуть влево", onClick: () => reorder(col, col.position - 1) });
    if (col.position < columns.length - 1)
      items.push({ key: "right", label: "Сдвинуть вправо", onClick: () => reorder(col, col.position + 1) });
    return items;
  }
  const alert = error && <Alert type="error" title={error} closable onClose={() => setError("")} />;
  return (
    <section className="bv kb">
      <div className="bv-actions">
        <Filters
          board
          columns={columns}
          members={members}
          query={q}
          apply={(v) => {
            setQ(v);
            setError("");
          }}
          disabled={busy}
        />
        {manage && (
          <Button icon={<PlusOutlined />} onClick={() => openColumn()}>
            Добавить столбец
          </Button>
        )}
        {query && <Button onClick={() => setQ({})}>Сбросить фильтры</Button>}
      </div>
      {!draft && alert}
      <Spin spinning={busy || loading}>
        <div className="kb-track">
          {columns.map((col) => (
            <section
              key={col.id}
              className="kb-col"
              style={{ "--tone": col.color } as React.CSSProperties}
              onDragOver={(e) => {
                if (drag.current) e.preventDefault();
              }}
              onDrop={(e) => {
                e.preventDefault();
                drop(col);
              }}
            >
              <header>
                {manage && col.position > 0 && (
                  <span
                    className="kb-handle"
                    draggable
                    onDragStart={() => {
                      drag.current = { col };
                    }}
                    onDragEnd={() => {
                      drag.current = undefined;
                    }}
                  >
                    <HolderOutlined />
                  </span>
                )}
                <strong>{col.title}</strong>
                <span className="kb-count">{col.count}</span>
                {manage && col.position > 0 && (
                  <Dropdown trigger={["click"]} menu={{ items: menu(col) }}>
                    <Button aria-label={"Меню " + col.title} type="text" icon={<MoreOutlined />} />
                  </Dropdown>
                )}
              </header>
              {col.cards.map((card) => (
                <article
                  key={card.id}
                  draggable={!query && card.can_edit}
                  onDragStart={() => {
                    drag.current = { col, card };
                  }}
                  onDragEnd={() => {
                    drag.current = undefined;
                  }}
                  onDrop={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    drop(col, card);
                  }}
                >
                  <div className="kb-line">
                    <small>{card.block_title}</small>
                    {card.can_edit && (
                      <Dropdown
                        trigger={["click"]}
                        menu={{
                          items: columns
                            .filter((c) => c.id !== col.id)
                            .map((c) => ({
                              key: String(c.id),
                              label: c.title,
                              onClick: () => change(card, c.id),
                            })),
                        }}
                      >
                        <Button
                          type="text"
                          aria-label={"Переместить " + card.title}
                          icon={<MoreOutlined />}
                        />
                      </Dropdown>
                    )}
                  </div>
                  <button
                    className="kb-title"
                    onClick={() =>
                      run(
                        async () =>
                          setEditor({
                            task: await api<Task>("tasks/" + card.id + "/"),
                            block: card.block_title,
                          }),
                        false,
                      )
                    }
                  >
                    {card.title}
                  </button>
                  <div className="kb-line">
                    <span>{card.executor?.name || "Не назначен"}</span>
                    {(card.start_date || card.end_date) && (
                      <span>
                        <CalendarOutlined /> {short(card.start_date)} – {short(card.end_date)}
                      </span>
                    )}
                  </div>
                  <footer>
                    {card.can_edit && (
                      <Popconfirm
                        title="Убрать с доски?"
                        description="Задача останется в бэклоге."
                        okText="Убрать"
                        cancelText="Отмена"
                        onConfirm={() =>
                          run(() =>
                            api("tasks/" + card.id + "/", "PATCH", {
                              version: card.version,
                              on_kanban: false,
                            }),
                          )
                        }
                      >
                        <Button>Убрать из Канбана</Button>
                      </Popconfirm>
                    )}
                    {card.can_complete && (
                      <Popconfirm
                        title="Завершить задачу?"
                        description="Она исчезнет с доски и останется в бэклоге."
                        okText="Завершить"
                        cancelText="Отмена"
                        onConfirm={() =>
                          run(() =>
                            api(
                              "tasks/" + card.id + "/complete/",
                              "POST",
                              { version: card.version },
                              crypto.randomUUID(),
                            ),
                          )
                        }
                      >
                        <Button className="bv-finish" icon={<CheckOutlined />}>
                          Завершить
                        </Button>
                      </Popconfirm>
                    )}
                  </footer>
                </article>
              ))}
            </section>
          ))}
        </div>
      </Spin>

      {draft && (
        <Modal
          open
          title={draft.col ? "Изменить столбец" : "Добавить столбец"}
          onCancel={() => setDraft(undefined)}
          cancelText="Отмена"
          okText="Сохранить"
          confirmLoading={busy}
          okButtonProps={{ disabled: !draft.title.trim() }}
          onOk={() =>
            run(async () => {
              const data = { title: draft.title.trim(), color: draft.color, board_version };
              if (draft.col) await api(url(draft.col.id), "PATCH", { ...data, version: draft.col.version });
              else await api(base + "columns/", "POST", data, draft.key);
              setDraft(undefined);
            })
          }
        >
          {alert}
          <Input
            placeholder="Название столбца"
            maxLength={255}
            value={draft.title}
            onChange={(e) => setDraft({ ...draft, title: e.target.value, key: crypto.randomUUID() })}
          />
          <label>
            Цвет{" "}
            <input
              type="color"
              value={draft.color}
              onChange={(e) => setDraft({ ...draft, color: e.target.value, key: crypto.randomUUID() })}
            />
          </label>
        </Modal>
      )}
      {preview && (
        <Modal
          open
          title={"Удалить столбец «" + columns.find((c) => c.id === preview.column_id)?.title + "»?"}
          onCancel={() => setPreview(undefined)}
          okText="Удалить"
          cancelText="Отмена"
          confirmLoading={busy}
          okButtonProps={{ danger: true, disabled: !preview.can_delete }}
          onOk={() =>
            run(async () => {
              await api(
                url(preview.column_id) +
                  "?version=" +
                  preview.version +
                  "&membership_version=" +
                  preview.membership_version +
                  (preview.task_count ? "&confirm=true" : ""),
                "DELETE",
              );
              setPreview(undefined);
              setQ({});
            })
          }
        >
          {preview.can_delete ? (
            <p>
              Безвозвратно удалятся задачи ({preview.task_count}) и работы ({preview.work_count}), включая
              скрытые фильтрами. Они исчезнут и из бэклога.
            </p>
          ) : (
            <p>Недостаточно прав для удаления столбца.</p>
          )}
        </Modal>
      )}
      {editor && (
        <Editor
          row={editor.task}
          members={members}
          block={editor.block}
          refresh={refresh}
          close={() => setEditor(undefined)}
          edit={() => {}}
        />
      )}
    </section>
  );
}
