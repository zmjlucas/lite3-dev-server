import { useId, useLayoutEffect, useRef, useState, type KeyboardEvent } from "react";
import { Check, ChevronDown, type LucideIcon } from "lucide-react";
import "./dropdown.css";

type Option = {
  value: string;
  label: string;
  detail?: string;
  icon?: LucideIcon;
};

interface Props {
  label: string;
  value?: string;
  options: Option[];
  onChange(value: string): void;
  placeholder?: string;
  icon?: LucideIcon;
  className?: string;
  disabled?: boolean;
}

export default function Dropdown({ label, value, options, onChange, placeholder, icon, className = "", disabled }: Props) {
  const id = useId();
  const button = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLSpanElement>(null);
  const search = useRef({ text: "", time: 0 });
  const [active, setActive] = useState(-1);
  const selected = options.findIndex(option => option.value === value);
  const current = options[selected];
  const Icon = current?.icon ?? icon;
  const text = current?.label ?? placeholder ?? value ?? label;
  const open = !disabled && !!options[active];

  // The top layer keeps the list inside its window and above scroll containers and dialogs.
  useLayoutEffect(() => {
    if (!open) return;
    const trigger = button.current!;
    const list = menu.current!;
    const view = trigger.ownerDocument.defaultView!;
    const rect = trigger.getBoundingClientRect();
    const width = view.innerWidth - 16;
    list.style.minWidth = Math.min(width, rect.width, 400) + "px";
    list.style.maxHeight = "";
    list.showPopover();
    const below = view.innerHeight - rect.bottom - 13;
    const above = rect.top - 13;
    const up = list.offsetHeight > below && above > below;
    list.style.maxHeight = Math.min(list.offsetHeight, up ? above : below) + "px";
    list.style.left = Math.max(8, Math.min(rect.left, width + 8 - list.offsetWidth)) + "px";
    list.style.top = (up ? rect.top - 5 - list.offsetHeight : rect.bottom + 5) + "px";
    const dismiss = (event: Event) => {
      if (event.target !== list) setActive(-1);
    };
    const outsidePointer = (event: PointerEvent) => {
      const target = event.target as Node | null;
      if (target && (trigger.contains(target) || list.contains(target))) return;
      setActive(-1);
    };
    view.addEventListener("resize", dismiss);
    view.addEventListener("scroll", dismiss, true);
    view.document.addEventListener("pointerdown", outsidePointer, true);
    return () => {
      view.removeEventListener("resize", dismiss);
      view.removeEventListener("scroll", dismiss, true);
      view.document.removeEventListener("pointerdown", outsidePointer, true);
      if (list.isConnected) list.hidePopover();
    };
  }, [open]);

  useLayoutEffect(() => {
    if (open) menu.current!.children[active].scrollIntoView({ block: "nearest" });
  }, [open, active]);

  function choose(index: number) {
    setActive(-1);
    onChange(options[index].value);
  }

  function keyDown(event: KeyboardEvent<HTMLButtonElement>) {
    const last = options.length - 1;
    const start = Math.max(0, selected);
    const prefix = open && event.timeStamp - search.current.time < 600 ? search.current.text : "";
    if (event.key.length === 1 && (event.key !== " " || prefix)) {
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const key = event.key.toLowerCase();
      const query = prefix === key ? key : prefix + key;
      search.current = { text: query, time: event.timeStamp };
      const first = open ? active + Number(query === key) : 0;
      for (let i = 0; i < options.length; i++) {
        const index = (first + i) % options.length;
        if (options[index].label.toLowerCase().startsWith(query)) {
          setActive(index);
          break;
        }
      }
    } else switch (event.key) {
      case "Enter":
      case " ":
        if (open) choose(active);
        else setActive(start);
        break;
      case "Escape":
        if (!open) return;
        setActive(-1);
        break;
      case "ArrowDown": setActive(open ? Math.min(active + 1, last) : start); break;
      case "ArrowUp": setActive(open ? Math.max(0, active - 1) : selected < 0 ? last : selected); break;
      case "Home": setActive(0); break;
      case "End": setActive(last); break;
      default: return;
    }
    event.preventDefault();
    event.stopPropagation();
  }

  return <>
    <button type="button" ref={button} role="combobox" className={"studio-dropdown " + className}
      aria-label={label} title={text} aria-expanded={open} aria-controls={id}
      aria-activedescendant={open ? id + "-" + active : undefined}
      disabled={disabled || !options.length} onKeyDown={keyDown} onBlur={() => setActive(-1)}
      onMouseDown={event => {
        if (open) event.preventDefault();
      }}
      onClick={event => {
        if (open) {
          setActive(-1);
          return;
        }
        event.currentTarget.focus({ preventScroll: true });
        setActive(Math.max(0, selected));
      }}>
      {Icon && <Icon size={16} aria-hidden="true" className="dropdown-icon"/>}
      <span>{text}</span><ChevronDown size={15} aria-hidden="true" className="dropdown-arrow"/>
    </button>
    <span ref={menu} id={id} className="studio-options" popover="manual" role="listbox" aria-label={label}
      onMouseDown={event => event.preventDefault()}>
      {open && options.map(({ value, label, detail, icon: OptionIcon }, i) =>
        <span key={value} id={id + "-" + i} role="option" tabIndex={-1} onKeyDown={event => { if (event.key === "Enter") choose(i); }} aria-selected={i === selected}
          data-active={i === active} onMouseMove={() => setActive(i)} onClick={event => { event.preventDefault(); choose(i); }}>
          {OptionIcon && <OptionIcon size={17} aria-hidden="true"/>}
          <span>{label}{detail && <small>{detail}</small>}</span>
          {i === selected && <Check size={16} strokeWidth={2.4} aria-hidden="true"/>}
        </span>)}
    </span>
  </>;
}
