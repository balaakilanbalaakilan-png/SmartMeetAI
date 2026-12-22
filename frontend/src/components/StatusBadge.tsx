import React from 'react';
import {
  AlertCircle,
  Ban,
  CheckCircle2,
  Clock,
  PhoneOff,
  Settings,
  Send,
  SkipForward,
} from 'lucide-react';

export function StatusBadge({ status }: { status?: string | null }) {
  const s = (status || 'none').toLowerCase();

  let cls = 'badge-neutral';
  let label = s.replace(/_/g, ' ');
  let icon: React.ReactNode = null;

  if (['delivered', 'read', 'completed', 'confirmed'].includes(s)) {
    cls = 'badge-ok';
    icon = <CheckCircle2 size={12} />;
  } else if (['accepted', 'sent', 'processing'].includes(s)) {
    cls = 'badge-info';
    icon = <Send size={12} />;
  } else if (['scheduled', 'pending'].includes(s)) {
    cls = 'badge-info';
    icon = <Clock size={12} />;
  } else if (s === 'configuration_required') {
    cls = 'badge-warn';
    label = 'setup required';
    icon = <Settings size={12} />;
  } else if (['busy', 'no_answer'].includes(s)) {
    cls = 'badge-warn';
    icon = <PhoneOff size={12} />;
  } else if (s === 'failed') {
    cls = 'badge-err';
    icon = <AlertCircle size={12} />;
  } else if (s === 'cancelled') {
    cls = 'badge-neutral';
    icon = <Ban size={12} />;
  } else if (s === 'skipped') {
    cls = 'badge-neutral';
    icon = <SkipForward size={12} />;
  }

  return (
    <span className={`badge ${cls}`}>
      {icon}
      {label}
    </span>
  );
}
