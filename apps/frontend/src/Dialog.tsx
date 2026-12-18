import { useEffect, useRef, type ReactNode } from "react";

type Props = { title: string; busy: boolean; close: () => void; children: ReactNode };

export function Dialog({ title, busy, close, children }: Props) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current!;
    dialog.showModal();
    return () => dialog.close();
  }, []);

  return (
    <dialog ref={ref} aria-labelledby="dialog-title" onCancel={event => {
      event.preventDefault();
      if (!busy) close();
    }}>
      <div className="bar">
        <h2 id="dialog-title">{title}</h2>
        <button type="button" className="secondary dismiss" onClick={close} disabled={busy}
          aria-label="Закрыть">×</button>
      </div>
      {children}
    </dialog>
  );
}
