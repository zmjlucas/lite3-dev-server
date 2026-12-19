import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { Search } from "lucide-react";
import { filterCommands, type CommandGroup, type PaletteCommand } from "./paletteCommands";
import "./command-palette.css";

const groupOrder: readonly CommandGroup[] = ["Presets", "Panels", "Layouts", "Appearance", "App"];

type GroupedCommands = {
  group: CommandGroup;
  items: { command: PaletteCommand; index: number }[];
};

function groupCommands(commands: readonly PaletteCommand[]): GroupedCommands[] {
  const buckets = new Map<CommandGroup, PaletteCommand[]>();
  for (const command of commands) {
    const list = buckets.get(command.group);
    if (list) list.push(command);
    else buckets.set(command.group, [command]);
  }
  const groups: GroupedCommands[] = [];
  let index = 0;
  for (const group of groupOrder) {
    const list = buckets.get(group);
    if (!list?.length) continue;
    groups.push({
      group,
      items: list.map(command => ({ command, index: index++ })),
    });
  }
  return groups;
}

export default function CommandPalette({
  open,
  onClose,
  commands,
}: {
  open: boolean;
  onClose(): void;
  commands: PaletteCommand[];
}) {
  const listId = useId();
  const panelRef = useRef<HTMLElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const [query, setQuery] = useState("");
  const [activeIndex, setActiveIndex] = useState(0);

  const filtered = useMemo(() => filterCommands(commands, query), [commands, query]);
  const groups = useMemo(() => groupCommands(filtered), [filtered]);
  const ordered = useMemo(() => groups.flatMap(g => g.items.map(item => item.command)), [groups]);

  useEffect(() => {
    setActiveIndex(0);
  }, [query, open]);

  useEffect(() => {
    const panel = panelRef.current;
    if (!panel) return;
    const onToggle = (event: Event) => {
      const state = (event as ToggleEvent).newState;
      if (state === "closed" && open) onClose();
    };
    panel.addEventListener("toggle", onToggle);
    return () => panel.removeEventListener("toggle", onToggle);
  }, [open, onClose]);

  useEffect(() => {
    const panel = panelRef.current;
    if (!panel) return;
    if (open) {
      setQuery("");
      setActiveIndex(0);
      try {
        if (!panel.matches?.(":popover-open")) panel.showPopover?.();
      } catch {
        // Ignore if popover API is unavailable in a test environment.
      }
      requestAnimationFrame(() => inputRef.current?.focus());
    } else {
      try {
        if (panel.matches?.(":popover-open")) panel.hidePopover?.();
      } catch {
        // Ignore if popover API is unavailable in a test environment.
      }
    }
  }, [open]);

  useEffect(() => {
    if (!open || !ordered.length) return;
    const el = listRef.current?.querySelector<HTMLElement>(`[data-index="${activeIndex}"]`);
    el?.scrollIntoView({ block: "nearest" });
  }, [open, activeIndex, ordered.length]);

  function closePalette() {
    const panel = panelRef.current;
    try {
      if (panel?.matches?.(":popover-open")) panel.hidePopover?.();
    } catch {
      // Ignore in test environments without popover support.
    }
    onClose();
  }

  function execute(command: PaletteCommand | undefined) {
    if (!command) return;
    closePalette();
    command.run();
  }

  function handleKeyDown(event: KeyboardEvent<HTMLElement>) {
    if (
      event.key === "Escape" ||
      (event.key.toLowerCase() === "k" &&
        (event.metaKey || event.ctrlKey) &&
        !event.altKey &&
        !event.shiftKey)
    ) {
      event.preventDefault();
      event.stopPropagation();
      closePalette();
      return;
    }
    if (!ordered.length) return;
    switch (event.key) {
      case "ArrowDown":
        event.preventDefault();
        setActiveIndex(i => (i + 1) % ordered.length);
        break;
      case "ArrowUp":
        event.preventDefault();
        setActiveIndex(i => (i - 1 + ordered.length) % ordered.length);
        break;
      case "Home":
        event.preventDefault();
        setActiveIndex(0);
        break;
      case "End":
        event.preventDefault();
        setActiveIndex(ordered.length - 1);
        break;
      case "Enter":
        event.preventDefault();
        execute(ordered[activeIndex]);
        break;
    }
  }

  const activeCommandId = ordered[activeIndex] ? `${listId}-opt-${activeIndex}` : undefined;

  return (
    <section
      ref={panelRef}
      role="dialog"
      aria-label="Command palette"
      popover="auto"
      className="command-palette"
      onKeyDown={handleKeyDown}
    >
      <div className="command-palette-search">
        <Search size={15} strokeWidth={1.75} aria-hidden="true" />
        <input
          ref={inputRef}
          type="text"
          role="combobox"
          aria-label="Search commands"
          aria-expanded={open}
          aria-controls={listId}
          aria-activedescendant={activeCommandId}
          aria-autocomplete="list"
          placeholder="Type a command or jump to panel…"
          value={query}
          onChange={e => setQuery(e.target.value)}
        />
        <kbd>Esc</kbd>
      </div>

      <div ref={listRef} id={listId} role="listbox" aria-label="Commands" className="command-palette-list">
        {groups.length === 0 ? (
          <div className="command-palette-empty">No matching commands</div>
        ) : (
          groups.map(({ group, items }) => (
            <div key={group} className="command-palette-group" role="presentation">
              <div className="command-palette-group-label">{group}</div>
              {items.map(({ command, index }) => {
                const isSelected = index === activeIndex;
                return (
                  <button
                    key={command.id}
                    id={`${listId}-opt-${index}`}
                    data-index={index}
                    type="button"
                    role="option"
                    tabIndex={-1}
                    aria-selected={isSelected}
                    className={`command-palette-item${isSelected ? " active" : ""}`}
                    onMouseDown={e => e.preventDefault()}
                    onMouseEnter={() => setActiveIndex(index)}
                    onClick={() => execute(command)}
                  >
                    <span className="command-palette-text">
                      <span className="command-palette-label">{command.label}</span>
                      {command.detail && <span className="command-palette-detail">{command.detail}</span>}
                    </span>
                    <span className="command-palette-meta">
                      {command.badge && <span className="badge">{command.badge}</span>}
                      {command.shortcut && <kbd>{command.shortcut}</kbd>}
                    </span>
                  </button>
                );
              })}
            </div>
          ))
        )}
      </div>

      <div className="command-palette-footer" aria-hidden="true">
        <span><kbd>↑</kbd><kbd>↓</kbd> Navigate</span>
        <span><kbd>↵</kbd> Open</span>
        <span><kbd>Esc</kbd> Close</span>
      </div>
    </section>
  );
}
