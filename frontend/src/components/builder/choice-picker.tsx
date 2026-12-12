"use client";

import { useId, useMemo, useRef, useState, type KeyboardEvent } from "react";

/**
 * 입력해서 거르는 선택 상자 — 특성·도구·기술 (2026-12-12 사용자 요청).
 *
 * 드롭다운에서 스크롤로 찾는 대신 이름 일부를 쳐서 좁힌다. **목록에 있는 값만 고를 수 있다.**
 * 입력한 글자를 그대로 값으로 받지 않는다 — 백엔드가 모르는 id 가 계산에 들어가면 안 된다.
 * 고르지 않고 칸을 벗어나면 원래 값으로 돌아간다.
 *
 * 거르는 방식은 이름(한글)과 id 의 부분 일치다. 표시용 검색이라 유사도 매칭은 하지 않는다.
 */

export type PickerOption = {
  value: string;
  /** 목록과 입력칸에 보이는 이름 (예: "구애스카프"). */
  label: string;
  /** 이름 뒤에 작게 붙는 보조 정보 (예: "31.2%", "계산 안 함"). */
  hint?: string;
  /** 같은 group 끼리 묶어 머리말을 단다. 입력 순서대로 나온다. */
  group?: string;
};

const INPUT =
  "block w-full rounded-md border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-slate-100 placeholder:text-slate-500 focus:border-sky-500 focus:outline-none";

export function ChoicePicker({
  options,
  value,
  onChange,
  emptyLabel,
  placeholder,
  ariaLabel,
}: {
  options: PickerOption[];
  value: string | null;
  onChange: (value: string | null) => void;
  /** 주면 맨 위에 "값 없음" 선택지를 둔다 (예: "없음", "(빼기)"). */
  emptyLabel?: string;
  placeholder?: string;
  ariaLabel: string;
}) {
  const listId = useId();
  const [query, setQuery] = useState<string | null>(null); // null = 입력 중이 아님
  const [active, setActive] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);

  const selected = options.find((option) => option.value === value) ?? null;
  const open = query !== null;

  const filtered = useMemo(() => {
    const needle = (query ?? "").trim().toLowerCase();
    const matches = needle
      ? options.filter(
          (option) =>
            option.label.toLowerCase().includes(needle) || option.value.toLowerCase().includes(needle),
        )
      : options;
    const empty: (PickerOption | null)[] = emptyLabel !== undefined && !needle ? [null] : [];
    return [...empty, ...matches];
  }, [options, query, emptyLabel]);

  function close() {
    setQuery(null);
    setActive(0);
  }

  function pick(option: PickerOption | null) {
    onChange(option === null ? null : option.value);
    close();
    inputRef.current?.blur();
  }

  function onKeyDown(event: KeyboardEvent<HTMLInputElement>) {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (!open) setQuery("");
      setActive((index) => Math.min(index + 1, filtered.length - 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive((index) => Math.max(index - 1, 0));
    } else if (event.key === "Enter") {
      if (!open) return;
      event.preventDefault();
      if (filtered.length > 0) pick(filtered[Math.min(active, filtered.length - 1)]);
    } else if (event.key === "Escape") {
      close();
      inputRef.current?.blur();
    }
  }

  const shown = open ? query : selected ? selected.label : value === null ? (emptyLabel ?? "") : value;

  let lastGroup: string | undefined;
  return (
    <div className="relative">
      <input
        ref={inputRef}
        type="text"
        role="combobox"
        aria-label={ariaLabel}
        aria-expanded={open}
        aria-controls={listId}
        aria-autocomplete="list"
        autoComplete="off"
        className={INPUT}
        placeholder={open ? (selected?.label ?? placeholder) : placeholder}
        value={shown}
        onFocus={() => {
          setQuery("");
          setActive(0);
        }}
        onChange={(event) => {
          setQuery(event.target.value);
          setActive(0);
        }}
        onBlur={close}
        onKeyDown={onKeyDown}
      />
      {open && (
        <ul
          id={listId}
          role="listbox"
          className="absolute z-20 mt-1 max-h-72 w-full overflow-y-auto rounded-md border border-slate-700 bg-slate-950 py-1 text-sm shadow-lg"
        >
          {filtered.length === 0 && <li className="px-3 py-2 text-slate-500">일치하는 항목 없음</li>}
          {filtered.map((option, index) => {
            const header =
              option !== null && option.group !== undefined && option.group !== lastGroup ? (
                <li
                  key={`group-${option.group}`}
                  role="presentation"
                  className="px-3 pt-2 pb-1 text-xs font-semibold text-slate-500"
                >
                  {option.group}
                </li>
              ) : null;
            if (option !== null) lastGroup = option.group;
            const isActive = index === active;
            const isSelected = option === null ? value === null : option.value === value;
            return [
              header,
              <li
                key={option === null ? "__empty" : option.value}
                role="option"
                aria-selected={isSelected}
                className={`flex cursor-pointer items-baseline justify-between gap-2 px-3 py-1.5 ${
                  isActive ? "bg-slate-800 text-slate-100" : "text-slate-300"
                } ${isSelected ? "font-semibold text-sky-300" : ""}`}
                // mousedown 에서 고른다 — click 까지 기다리면 입력칸의 blur 가 먼저 목록을 닫는다.
                onMouseDown={(event) => {
                  event.preventDefault();
                  pick(option);
                }}
                onMouseEnter={() => setActive(index)}
              >
                <span>{option === null ? emptyLabel : option.label}</span>
                {option?.hint && <span className="text-xs text-slate-500">{option.hint}</span>}
              </li>,
            ];
          })}
        </ul>
      )}
    </div>
  );
}
