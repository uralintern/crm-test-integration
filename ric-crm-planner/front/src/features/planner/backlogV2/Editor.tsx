import { useEffect, useRef, useState } from "react";
import { CheckOutlined, CloseOutlined, DeleteOutlined, PlusOutlined } from "@ant-design/icons";
import Grid, { Badge } from "./Grid";
import { Switch, Alert, Button, Checkbox, Input, Modal, Popconfirm, Select } from "antd";
import {
  api,
  explain,
  kind,
  label,
  path,
  type Member,
  type Row,
  type Block,
  type Task,
  type Work,
} from "./api";

type Props = {
  stage?: string;
  block?: string;
  edit: (row: Row) => void;
  move?: (row: Row) => void;
  row: Row;
  members: Member[];
  close: () => void;
  refresh: () => void;
};

export default function Editor({ row, members, close, refresh, stage, block, edit, move }: Props) {
  const task = "block_id" in row;
  const person = task ? row.executor : "responsible" in row ? row.responsible : null;
  const [mode, setMode] = useState(false);
  const [adding, setAdding] = useState(false);
  const [onBoard, setOnBoard] = useState(task && row.on_kanban);
  const [nested, setNested] = useState<Row[]>("blocks" in row ? row.blocks : "tasks" in row ? row.tasks : []);
  const [owner, setOwner] = useState(person?.id);
  const [title, setTitle] = useState(row.title);
  const [description, setDescription] = useState(row.description);
  const [start, setStart] = useState(row.start_date || "");
  const [end, setEnd] = useState(row.end_date || "");
  const [work, setWork] = useState<Work[]>();
  const [revision, setRevision] = useState(0);
  const [newWork, setNewWork] = useState("");
  const [rename, setRename] = useState<Work>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const workKey = useRef("");
  const completeKey = useRef("");
  const url = path(row);
  const editable = row.permissions.can_edit;
  const invalid = !!(task && start && end && end < start);

  useEffect(() => {
    if (!task) {
      if (!url.startsWith("blocks/")) return;
      const abort = new AbortController();
      api<Block>(url, "GET", undefined, undefined, abort.signal)
        .then((b) => {
          if (!abort.signal.aborted) setNested(b.tasks);
        })
        .catch((e) => {
          if (!abort.signal.aborted) setError(explain(e));
        });
      return () => abort.abort();
    }
    const controller = new AbortController();
    const { signal } = controller;
    api<Task & { work_items: Work[] }>(url, "GET", undefined, undefined, signal)
      .then((data) => {
        if (!signal.aborted) setWork(data.work_items);
      })
      .catch((e) => {
        if (!signal.aborted) setError(explain(e));
      });
    return () => controller.abort();
  }, [url, task, revision]);

  async function submit(action: () => Promise<unknown>, finish = false) {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      await action();
      refresh();
      if (finish) close();
      else {
        setWork(undefined);
        setRevision((n) => n + 1);
      }
    } catch (e) {
      setError(explain(e));
      refresh();
    } finally {
      setBusy(false);
    }
  }
  function save() {
    const extra = task
      ? {
          start_date: start || null,
          end_date: end || null,
          ...(onBoard !== row.on_kanban ? { on_kanban: onBoard } : {}),
          executor_id: owner ?? null,
        }
      : "tasks" in row
        ? { responsible_id: owner ?? null }
        : {};
    return submit(
      () => api(url, "PATCH", { title: title.trim(), description, version: row.version, ...extra }),
      true,
    );
  }
  function addWork() {
    if (!newWork.trim()) return;
    workKey.current ||= crypto.randomUUID();
    return submit(async () => {
      await api(url + "work-items/", "POST", { title: newWork.trim() }, workKey.current);
      workKey.current = "";
      setNewWork("");
      setAdding(false);
    });
  }
  const dirty =
    (task && onBoard !== row.on_kanban) ||
    title !== row.title ||
    description !== row.description ||
    owner !== person?.id ||
    start !== (row.start_date || "") ||
    end !== (row.end_date || "");
  const button = (text: string) => (
    <Button
      type="primary"
      loading={busy}
      disabled={!title.trim() || invalid || !dirty || !!rename || !!newWork}
      onClick={save}
    >
      {text}
    </Button>
  );
  const startEditing = () => {
    if (editable && !busy) setMode(true);
  };
  const [board, setBoard] = useState<{ board_version: number; columns: { id: number; title: string }[] }>();
  const boardUrl =
    task && row.status.type !== "completed" && editable ? "teams/" + row.team_id + "/kanban/" : "";
  useEffect(() => {
    if (!boardUrl) return;
    const controller = new AbortController();
    api<NonNullable<typeof board>>(boardUrl, "GET", undefined, undefined, controller.signal)
      .then((data) => {
        if (!controller.signal.aborted) setBoard(data);
      })
      .catch((e) => {
        if (!controller.signal.aborted) setError(explain(e));
      });
    return () => controller.abort();
  }, [boardUrl]);
  const status = (
    <div>
      <small>Статус</small>
      {task && board ? (
        <Select
          aria-label="Статус"
          style={{ width: "100%" }}
          disabled={busy || dirty || !!newWork || !!rename}
          title={dirty ? "Сначала сохраните изменения" : "Переместить задачу на Канбан"}
          value={row.status.column_id ?? undefined}
          placeholder={row.status.title}
          options={board.columns.map((c) => ({ value: c.id, label: c.title }))}
          onChange={(column_id) =>
            submit(
              () =>
                api(boardUrl + "cards/" + row.id + "/move/", "POST", {
                  column_id,
                  version: row.version,
                  board_version: board.board_version,
                }),
              true,
            )
          }
        />
      ) : (
        <Badge row={row} />
      )}
    </div>
  );
  const ownerLabel = task ? "Исполнитель" : "Ответственный";
  const user = (
    <div>
      <small>{ownerLabel}</small>
      {mode ? (
        <Select
          allowClear
          showSearch
          optionFilterProp="label"
          placeholder="Не назначен"
          disabled={busy}
          options={
            person && !members.some((m) => m.value === person.id)
              ? [...members, { value: person.id, label: person.name }]
              : members
          }
          value={owner}
          onChange={setOwner}
        />
      ) : (
        person?.name || "Не назначен"
      )}
    </div>
  );
  const period = (name: string, value: string, set: (v: string) => void) => (
    <div>
      <small>{name}</small>
      {mode ? (
        <input
          type="date"
          aria-label={name}
          disabled={busy}
          value={value}
          onChange={(e) => set(e.target.value)}
        />
      ) : (
        value.split("-").reverse().join(".") || "—"
      )}
    </div>
  );
  return (
    <Modal
      open
      width={task ? 650 : 1135}
      closable={false}
      mask={{ closable: !dirty && !newWork && !rename }}
      className="bv-modal"
      onCancel={() => {
        if (!busy && !dirty && !newWork && !rename) close();
      }}
      footer={
        <div className="bv-footer">
          {move && editable && !("blocks" in row) && !mode && (
            <Button
              type="text"
              disabled={busy}
              onClick={() => {
                close();
                move(row);
              }}
            >
              Переместить
            </Button>
          )}
          {row.permissions.can_delete && (
            <Popconfirm
              title={"Удалить «" + row.title + "»?"}
              okText="Удалить"
              cancelText="Отмена"
              description={task ? "Работы этой задачи также будут удалены." : undefined}
              onConfirm={() => submit(() => api(url + "?version=" + row.version, "DELETE"), true)}
            >
              <Button type="primary" danger disabled={busy}>
                Удалить
              </Button>
            </Popconfirm>
          )}
          {mode
            ? button("Сохранить изменения")
            : task &&
              row.permissions.can_complete && (
                <Popconfirm
                  title="Завершить задачу?"
                  description="Вернуть её в работу через этот интерфейс нельзя."
                  okText="Завершить"
                  cancelText="Отмена"
                  onConfirm={() => {
                    completeKey.current ||= crypto.randomUUID();
                    return submit(
                      () => api(url + "complete/", "POST", { version: row.version }, completeKey.current),
                      true,
                    );
                  }}
                >
                  <Button
                    className="bv-finish"
                    icon={<CheckOutlined />}
                    disabled={busy || !!newWork || !!rename}
                  >
                    Завершить задачу
                  </Button>
                </Popconfirm>
              )}
        </div>
      }
    >
      <div className="bv-form">
        {(stage || block) && !("blocks" in row) && (
          <div className="bv-trail">
            {stage && "Этап: " + stage}
            {block && <div>Блок задач: {block}</div>}
          </div>
        )}
        <div className="bv-cardtop">
          <small>{label[kind(row)]}</small>
          <Popconfirm
            disabled={!dirty && !newWork && !rename}
            title="Закрыть без сохранения?"
            okText="Закрыть"
            cancelText="Отмена"
            onConfirm={close}
          >
            <Button
              type="text"
              aria-label="Закрыть"
              icon={<CloseOutlined />}
              disabled={busy}
              onClick={() => {
                if (!dirty && !newWork && !rename) close();
              }}
            />
          </Popconfirm>
        </div>
        {error && <Alert type="error" title={error} />}
        <div className="bv-main" onDoubleClick={startEditing}>
          {mode ? (
            <label>
              Название
              <Input autoFocus maxLength={255} value={title} onChange={(e) => setTitle(e.target.value)} />
            </label>
          ) : (
            <h2>{title}</h2>
          )}
          <hr />
          {mode ? (
            <label>
              Описание
              <Input.TextArea
                value={description}
                placeholder="Введите текст…"
                onChange={(e) => setDescription(e.target.value)}
                autoSize={{ minRows: 3, maxRows: 6 }}
              />
            </label>
          ) : (
            <p>{description || "Напишите описание"}</p>
          )}
          <div className={"bv-meta" + (mode ? " changing" : "")}>
            {!mode && task && (
              <>
                {period("Дата начала", start, setStart)}
                {period("Дата окончания", end, setEnd)}
              </>
            )}
            {!("blocks" in row) && user}
            {task && status}
            {mode && task && (
              <>
                {period("Дата начала", start, setStart)}
                {period("Дата окончания", end, setEnd)}
              </>
            )}
            {task && (
              <div>
                <small>Канбан</small>
                <Switch
                  checked={onBoard}
                  aria-label="Канбан"
                  disabled={!editable || busy || row.status.type === "completed"}
                  onChange={(v) => {
                    setMode(true);
                    setOnBoard(v);
                  }}
                />
              </div>
            )}
          </div>
          {editable && !mode && (
            <button className="bv-edit" onClick={startEditing}>
              Изменить поля
            </button>
          )}
        </div>
        {invalid && <Alert type="warning" title="Окончание не может быть раньше начала" />}
        {!task && (
          <>
            <small>{"blocks" in row ? "Блоки задач" : "Задачи"}</small>
            <Grid
              members={members}
              rows={nested}
              root={url + ("blocks" in row ? "blocks/" : "tasks/")}
              busy={busy}
              filtered={false}
              create={editable && row.status !== "completed"}
              edit={edit}
              mutate={async (action) => {
                let done = false;
                await submit(async () => {
                  await action();
                  done = true;
                });
                if (done && "blocks" in row) close();
                return done;
              }}
            />
          </>
        )}
        {task && (
          <>
            <div className="bv-cardtop">
              <small>Работы</small>
              <small>
                {work && work.filter((w) => w.is_done).length + " из " + work.length + " выполнено"}
              </small>
            </div>
            {!work && !error && "Загрузка…"}
            {!work && error && (
              <Button
                onClick={() => {
                  setError("");
                  setRevision((n) => n + 1);
                }}
              >
                Загрузить снова
              </Button>
            )}
            {work?.map((w) => {
              const endpoint = "work-items/" + w.id + "/";
              return (
                <div key={w.id} className="bv-work">
                  {rename?.id === w.id ? (
                    <>
                      <Input
                        maxLength={255}
                        value={rename.title}
                        onChange={(e) => setRename({ ...rename, title: e.target.value })}
                      />
                      <Button
                        disabled={busy || !rename.title.trim()}
                        onClick={() =>
                          submit(async () => {
                            await api(endpoint, "PATCH", { title: rename.title.trim(), version: w.version });
                            setRename(undefined);
                          })
                        }
                      >
                        Сохранить
                      </Button>
                      <Button disabled={busy} onClick={() => setRename(undefined)}>
                        Отмена
                      </Button>
                    </>
                  ) : (
                    <>
                      <Checkbox
                        checked={w.is_done}
                        aria-label={w.title}
                        disabled={!editable || busy}
                        onChange={() => submit(() => api(endpoint, "PATCH", { is_done: !w.is_done }))}
                      />
                      <button
                        className={w.is_done ? "done" : ""}
                        disabled={!editable || busy || !!rename}
                        onClick={() => setRename(w)}
                      >
                        {w.title}
                      </button>
                      {editable && (
                        <Popconfirm
                          title="Удалить работу?"
                          okText="Удалить"
                          cancelText="Отмена"
                          onConfirm={() => submit(() => api(endpoint, "DELETE"))}
                        >
                          <Button
                            type="text"
                            disabled={busy}
                            icon={<DeleteOutlined />}
                            aria-label="Удалить работу"
                          />
                        </Popconfirm>
                      )}
                    </>
                  )}
                </div>
              );
            })}
            {editable &&
              work &&
              (adding ? (
                <div className="bv-work">
                  <Input
                    autoFocus
                    maxLength={255}
                    placeholder="Новая работа"
                    disabled={busy}
                    value={newWork}
                    onPressEnter={addWork}
                    onChange={(e) => {
                      workKey.current = "";
                      setNewWork(e.target.value);
                    }}
                  />
                  <Button disabled={!newWork.trim() || busy} onClick={addWork}>
                    Добавить
                  </Button>
                  <Button
                    type="text"
                    disabled={busy}
                    icon={<CloseOutlined />}
                    onClick={() => {
                      setNewWork("");
                      setAdding(false);
                    }}
                  />
                </div>
              ) : (
                <Button className="bv-plus" icon={<PlusOutlined />} onClick={() => setAdding(true)}>
                  Добавить
                </Button>
              ))}
          </>
        )}
      </div>
    </Modal>
  );
}
