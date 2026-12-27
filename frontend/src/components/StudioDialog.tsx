import { useEffect, useRef, type ReactNode } from 'react';
import { X } from 'lucide-react';

export function StudioDialog({ title, close, children, wide = false }: {
  title: string; close: () => void; children: ReactNode; wide?: boolean;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const el = ref.current!;
    el.showModal();
    return () => el.close();
  }, []);
  return <dialog ref={ref} aria-label={title} className={'studio-dialog' + (wide ? ' wide' : '')}
    onCancel={(e) => { e.preventDefault(); close(); }}>
    <div className="dialog-title"><h2>{title}</h2>
      <button aria-label="Close" onClick={close}><X /></button></div>
    {children}
  </dialog>;
}
