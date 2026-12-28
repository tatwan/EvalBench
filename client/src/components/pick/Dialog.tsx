import { useEffect, useId, useRef, type ReactNode } from "react";

/** The browser's own dialog: Escape closes it, and the focus goes back to the button that opened it. */
export function Dialog({ title, children, onClose, close = "Close", action }: {
  title: ReactNode; children: ReactNode; onClose: () => void; close?: string; action?: ReactNode;
}) {
  const box = useRef<HTMLDialogElement>(null), name = useId();
  useEffect(() => {
    const dialog = box.current!;
    if (!dialog.open) dialog.showModal();
  }, []);
  return (
    <dialog ref={box} className="dlg" aria-labelledby={name} onClose={onClose}>
      <h2 id={name}>{title}</h2>
      {children}
      <div className="act">
        {action}
        <button type="button" className="btn b-line" onClick={() => box.current!.close()}>{close}</button>
      </div>
    </dialog>
  );
}
