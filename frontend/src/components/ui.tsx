import './ui.css';
import { useEffect, useId, useRef, useState, type ButtonHTMLAttributes, type HTMLAttributes, type InputHTMLAttributes, type ReactNode, type SelectHTMLAttributes, type TextareaHTMLAttributes } from 'react';

export function Button({ variant = 'primary', className = '', ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: 'primary' | 'secondary' | 'quiet' }) {
  return <button {...props} className={`ui-button ui-button-${variant} ${className}`.trim()} />;
}
export function IconButton({ label, children, variant = 'quiet', ...props }: ButtonHTMLAttributes<HTMLButtonElement> & { label: string; variant?: 'primary' | 'secondary' | 'quiet' }) {
  return <Button {...props} variant={variant} className={`ui-icon-button ${props.className || ''}`.trim()} aria-label={label} title={label}>{children}</Button>;
}
export function Input({ label, id, ...props }: InputHTMLAttributes<HTMLInputElement> & { label?: string }) {
  const generatedId = useId();
  const inputId = id || props.name || generatedId;
  return <label className="ui-field" htmlFor={inputId}>{label && <span>{label}</span>}<input {...props} id={inputId} className={`ui-input ${props.className || ''}`.trim()} /></label>;
}
export function Textarea({ label, id, ...props }: TextareaHTMLAttributes<HTMLTextAreaElement> & { label?: string }) {
  const generatedId = useId();
  const inputId = id || props.name || generatedId;
  return <label className="ui-field" htmlFor={inputId}>{label && <span>{label}</span>}<textarea {...props} id={inputId} className={`ui-textarea ${props.className || ''}`.trim()} /></label>;
}
export function Select({ label, id, children, ...props }: SelectHTMLAttributes<HTMLSelectElement> & { label?: string; children: ReactNode }) {
  const generatedId = useId();
  const inputId = id || props.name || generatedId;
  return <label className="ui-field" htmlFor={inputId}>{label && <span>{label}</span>}<select {...props} id={inputId} className={`ui-select ${props.className || ''}`.trim()}>{children}</select></label>;
}
export function Toggle({ label, checked, onChange, disabled, id }: { label: string; checked: boolean; onChange: (checked: boolean) => void; disabled?: boolean; id?: string }) {
  return <button id={id} type="button" role="switch" aria-checked={checked} disabled={disabled} className="ui-toggle" onClick={() => onChange(!checked)}><span aria-hidden="true" /><span>{label}</span></button>;
}
export function Checkbox({ label, id, ...props }: InputHTMLAttributes<HTMLInputElement> & { label: string }) {
  const generatedId = useId();
  const inputId = id || props.name || generatedId;
  return <label className="ui-checkbox" htmlFor={inputId}><input {...props} id={inputId} type="checkbox" /><span>{label}</span></label>;
}
export function Tabs<T extends string>({ label, items, value, onChange }: { label: string; items: readonly T[]; value: T; onChange: (value: T) => void }) {
  return <div className="ui-tabs" role="group" aria-label={label}>{items.map(item => <button type="button" key={item} aria-pressed={value === item} onClick={() => onChange(item)}>{item}</button>)}</div>;
}
export function Card({ className = '', ...props }: HTMLAttributes<HTMLDivElement>) {
  return <div {...props} className={`ui-card ${className}`.trim()} />;
}
export function Badge({ tone = 'neutral', children }: { tone?: 'neutral' | 'success' | 'warning' | 'danger'; children: ReactNode }) {
  return <span className={`ui-badge ui-badge-${tone}`}>{children}</span>;
}
export function Toast({ message, onDismiss, tone = 'neutral' }: { message: string; onDismiss: () => void; tone?: 'neutral' | 'success' | 'warning' | 'danger' }) {
  useEffect(() => { const timer = window.setTimeout(onDismiss, 6000); return () => window.clearTimeout(timer); }, [onDismiss]);
  return <div className={`ui-toast ui-toast-${tone}`} role={tone === 'danger' ? 'alert' : 'status'}>{message}<IconButton label="Dismiss message" variant="quiet" onClick={onDismiss}><Icon name="close" /></IconButton></div>;
}
export function Banner({ children, tone = 'neutral', role }: { children: ReactNode; tone?: 'neutral' | 'success' | 'warning' | 'danger'; role?: 'status' | 'alert' }) {
  return <div className={`ui-banner ui-banner-${tone}`} role={role || (tone === 'danger' ? 'alert' : 'status')}>{children}</div>;
}
export function Dialog({ open, onClose, label, children, className = '' }: { open: boolean; onClose: () => void; label: string; children: ReactNode; className?: string }) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const dialog = ref.current;
    if (!dialog) return;
    if (open && !dialog.open) dialog.showModal();
    if (!open && dialog.open) dialog.close();
  }, [open]);
  return <dialog ref={ref} className={`ui-dialog ${className}`.trim()} aria-label={label} onClose={onClose} onCancel={onClose}>{children}</dialog>;
}
export function Drawer(props: { open: boolean; onClose: () => void; label: string; children: ReactNode }) {
  return <Dialog {...props} className="ui-drawer" />;
}
export function Skeleton({ lines = 3, className = '' }: { lines?: number; className?: string }) {
  return <div className={`ui-skeleton ${className}`} role="status" aria-label="Loading"><span className="sr-only">Loading</span>{Array.from({ length: Math.max(1, lines) }, (_, i) => <i key={i} />)}</div>;
}
export function EmptyState({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return <section className="ui-empty"><h2>{title}</h2>{children && <p>{children}</p>}{action}</section>;
}
export type ProgressStep = { label: string; state: 'done' | 'current' | 'upcoming' };
export function ProgressSteps({ steps, label = 'Progress' }: { steps: readonly ProgressStep[]; label?: string }) {
  return <ol className="ui-progress" aria-label={label}>{steps.map((step, index) => <li key={`${step.label}-${index}`} data-state={step.state} aria-current={step.state === 'current' ? 'step' : undefined}><span aria-hidden="true">{step.state === 'done' ? <Icon name="check" /> : index + 1}</span>{step.label}</li>)}</ol>;
}
export type TableColumn<T> = { key: keyof T | string; label: string; render?: (item: T) => ReactNode };
export function DataTable<T extends Record<string, unknown>>({ items, columns, label, rowLabel }: { items: readonly T[]; columns: readonly TableColumn<T>[]; label: string; rowLabel?: (item: T, index: number) => string }) {
  return <div className="ui-table-wrap" role="region" aria-label={label} tabIndex={0}><table className="ui-table"><caption>{label}</caption><thead><tr>{columns.map(col => <th scope="col" key={String(col.key)}>{col.label}</th>)}</tr></thead><tbody>{items.map((item, index) => <tr aria-label={rowLabel?.(item, index)} key={String(item.id ?? index)}>{columns.map(col => <td key={String(col.key)}>{col.render ? col.render(item) : String(item[col.key] ?? '—')}</td>)}</tr>)}</tbody></table></div>;
}
export function ChartCard<T extends Record<string, unknown>>({ title, items, labelFor, valueFor, columns, rowLabel }: { title: string; items: readonly T[]; labelFor: (item: T) => string; valueFor: (item: T) => number; columns: readonly TableColumn<T>[]; rowLabel?: (item: T, index: number) => string }) {
  const [asTable, setAsTable] = useState(false);
  return <Card className="ui-chart-card"><div className="ui-chart-head"><h2>{title}</h2><Button variant="quiet" type="button" aria-pressed={asTable} onClick={() => setAsTable(value => !value)}>{asTable ? 'Show chart' : 'View as table'}</Button></div>{!items.length ? <EmptyState title="No data yet" /> : asTable ? <DataTable items={items} columns={columns} label={`${title} data`} rowLabel={rowLabel} /> : <div className="ui-chart" role="list" aria-label={title}>{items.map((item, index) => { const value = Math.max(0, valueFor(item)); return <div className="ui-chart-item" role="listitem" key={String(item.id ?? index)}><span>{labelFor(item)}</span><div className="ui-chart-track"><i style={{ width: `${Math.min(100, value)}%` }} /></div><b>{value}</b></div>; })}</div>}</Card>;
}
export function StatTile({ label, value, note }: { label: string; value: string | number; note?: string }) {
  return <Card className="ui-stat"><span>{label}</span><strong>{value}</strong>{note && <small>{note}</small>}</Card>;
}
export function RoleBadge({ role }: { role: string }) {
  return <Badge tone={role.toLowerCase() === 'manager' ? 'success' : 'neutral'}>{role}</Badge>;
}
export type IconName = 'menu' | 'search' | 'camera' | 'upload' | 'close' | 'check' | 'chevron' | 'sun' | 'moon' | 'alert';
const iconPaths: Record<IconName, ReactNode> = {
  menu: <><path d="M4 6h16M4 12h16M4 18h16" /></>, search: <><circle cx="10.8" cy="10.8" r="6.5" /><path d="m16 16 4 4" /></>, camera: <><path d="M4 7h4l1.5-2h5L16 7h4v12H4z" /><circle cx="12" cy="13" r="3.5" /></>, upload: <><path d="M12 16V4m-4 4 4-4 4 4" /><path d="M5 15v5h14v-5" /></>, close: <><path d="m6 6 12 12M18 6 6 18" /></>, check: <><path d="m4 12 5 5L20 6" /></>, chevron: <><path d="m6 9 6 6 6-6" /></>, sun: <><circle cx="12" cy="12" r="4" /><path d="M12 2v2m0 16v2M4.9 4.9l1.4 1.4m11.4 11.4 1.4 1.4M2 12h2m16 0h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4" /></>, moon: <><path d="M20 15.3A8.3 8.3 0 0 1 8.7 4 8.5 8.5 0 1 0 20 15.3Z" /></>, alert: <><path d="M12 3 2.7 20h18.6L12 3Z" /><path d="M12 9v5m0 3h.01" /></>,
};
export function Icon({ name, size = 20 }: { name: IconName; size?: number }) {
  return <svg aria-hidden="true" focusable="false" width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round">{iconPaths[name]}</svg>;
}
