import { useState } from "react";
import { Button, DatePicker, Popover, Checkbox } from "antd";
import {
  CalendarOutlined,
  CheckCircleOutlined,
  DownOutlined,
  SlidersOutlined,
  UserOutlined,
  AimOutlined,
} from "@ant-design/icons";
import dayjs from "dayjs";
import ru from "antd/es/date-picker/locale/ru_RU";
import type { Member } from "./api";

type Query = Record<string, string>;
type Props = {
  members: Member[];
  query: Query;
  apply: (q: Query) => void;
  disabled?: boolean;
  board?: boolean;
  columns?: { id: number; title: string }[];
};

export default function Filters({ members, query, apply, disabled, board, columns }: Props) {
  const [open, setOpen] = useState(false);
  const [draft, setDraft] = useState<Query>({});
  const count = Object.values(query).filter(Boolean).length;
  function toggle(key: string, value: string) {
    const set = new Set(draft[key]?.split(",").filter(Boolean));
    if (set.has(value)) set.delete(value);
    else set.add(value);
    setDraft({ ...draft, [key]: [...set].join(",") });
  }
  function chip(key: string, value: string, text: string) {
    return (
      <button
        type="button"
        key={value}
        className={"bv-chip " + value}
        aria-pressed={!!draft[key]?.split(",").includes(value)}
        onClick={() => toggle(key, value)}
      >
        {text}
      </button>
    );
  }
  function commit(q: Query) {
    apply(q);
    setOpen(false);
  }
  return (
    <Popover
      open={open}
      trigger="click"
      placement="bottomLeft"
      arrow={false}
      onOpenChange={(v) => {
        if (v) setDraft(query);
        setOpen(v);
      }}
      styles={{ container: { padding: 0, borderRadius: 12 } }}
      content={
        <div className="bv-filters">
          <strong>Фильтры</strong>
          <section>
            <h4>
              <UserOutlined /> Исполнитель
            </h4>
            {members.length
              ? members.map((m) => chip("executor", String(m.value), m.label))
              : "В команде нет участников"}
          </section>
          {board && (
            <section>
              <h4>Столбцы</h4>
              {columns?.map((c) => chip("column_id", String(c.id), c.title))}
            </section>
          )}{" "}
          {!board && (
            <section>
              <h4>
                <AimOutlined /> Статус
              </h4>
              {chip("status", "new", "Новая задача")}
              {chip("status", "completed", "Завершена")}
            </section>
          )}
          <section>
            <h4>
              <CalendarOutlined /> Сроки задачи
            </h4>
            <div className="bv-period">
              {["date_from", "date_to"].map((key, i) => (
                <DatePicker
                  key={key}
                  locale={ru}
                  format="DD.MM.YYYY"
                  placeholder={i ? "Дата окончания" : "Дата начала"}
                  inputReadOnly
                  suffixIcon={null}
                  disabledDate={(d) =>
                    i
                      ? !!draft.date_from && d.isBefore(draft.date_from, "day")
                      : !!draft.date_to && d.isAfter(draft.date_to, "day")
                  }
                  value={draft[key] ? dayjs(draft[key]) : null}
                  onChange={(v) => setDraft({ ...draft, [key]: v?.format("YYYY-MM-DD") || "" })}
                />
              ))}
            </div>
          </section>
          {!board && (
            <section>
              <h4>
                <CheckCircleOutlined /> Задачи
              </h4>
              <Checkbox
                checked={draft.on_kanban === "true"}
                onChange={(e) => setDraft({ ...draft, on_kanban: e.target.checked ? "true" : "" })}
              >
                Отражены на Канбан
              </Checkbox>
              <button
                className="bv-outside"
                aria-pressed={draft.on_kanban === "false"}
                onClick={() => setDraft({ ...draft, on_kanban: draft.on_kanban === "false" ? "" : "false" })}
              >
                Вне Канбана
              </button>
            </section>
          )}
          <footer>
            <Button type="primary" onClick={() => commit(draft)}>
              Применить
            </Button>
            <Button onClick={() => commit({})}>Сбросить всё</Button>
          </footer>
        </div>
      }
    >
      <Button disabled={disabled} icon={<SlidersOutlined />}>
        Фильтры{count ? " · " + count : ""} <DownOutlined />
      </Button>
    </Popover>
  );
}
