import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import api from '../../lib/api';
import { Bell, Menu } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';

const Topbar = ({ mobileNavOpen, mobileMenuButtonRef, onMenuClick }) => {
  const { user } = useAuth();

  const [inbox, setInbox] = useState(null);
  const [inboxError, setInboxError] = useState(false);
  useEffect(() => {
    let active = true;
    let pending = false;
    const refresh = async () => {
      if (!user?.id || pending || document.hidden) return;
      pending = true;
      try {
        const { data } = await api.get('/notifications', { params: { limit: 10 } });
        if (active) { setInbox(data); setInboxError(false); }
      } catch { if (active) setInboxError(true); }
      finally { pending = false; }
    };
    setInbox(null);
    refresh();
    const timer = setInterval(refresh, 30000);
    return () => { active = false; clearInterval(timer); };
  }, [user?.id]);

  const displayName = user?.profile?.full_name || 'Citizen';
  const initials = displayName
    .split(' ')
    .map((n) => n[0])
    .join('')
    .slice(0, 2)
    .toUpperCase();

  return (
    <header className="h-16 border-b border-border/40 flex items-center justify-between px-4 sm:px-6 z-10 sticky top-0 bg-background/80 backdrop-blur-xl">
      <div className="flex items-center gap-4">
        <button
          ref={mobileMenuButtonRef}
          type="button"
          onClick={onMenuClick}
          aria-label={mobileNavOpen ? 'Close navigation menu' : 'Open navigation menu'}
          aria-expanded={mobileNavOpen}
          aria-controls="primary-navigation"
          className="md:hidden text-muted-foreground hover:text-foreground transition-colors p-2 rounded-lg hover:bg-secondary/60"
        >
          <Menu className="w-5 h-5" />
        </button>
      </div>

      <div className="flex items-center gap-3">
        <details className="relative">
          <summary className="flex cursor-pointer items-center gap-1 text-sm" aria-label="Recent notifications">
            <Bell className="h-5 w-5" />{inbox?.unread_count > 0 && <span>{inbox.unread_count}</span>}
          </summary>
          <div className="absolute right-0 top-8 max-h-80 w-64 space-y-2 overflow-y-auto rounded-xl border border-border bg-card p-3 text-sm shadow-lg">
            <strong>Recent notifications</strong>
            {inboxError ? <p>Notifications unavailable.</p> : !inbox ? <p>Loading…</p> : !inbox.notifications.length && <p>No notifications yet.</p>}
            {inbox?.notifications.map(item => <div key={item.id} className="border-t border-border pt-2">
              <strong>{item.title}</strong><p>{item.message}</p>
              {item.metadata?.application_id && <Link className="text-primary underline" to={`/applications/${item.metadata.application_id}`}>View application</Link>}
              {!item.is_read && <button className="ml-2 underline" onClick={async () => {
                try {
                  await api.patch(`/notifications/${item.id}/read`);
                  setInbox((await api.get('/notifications', { params: { limit: 10 } })).data);
                } catch { setInboxError(true); }
              }}>Mark read</button>}
            </div>)}
          </div>
        </details>
        {/* Profile */}
        <div className="flex items-center gap-3">
          <div className="hidden sm:block text-right">
            <p className="text-sm font-medium text-foreground leading-tight">{displayName}</p>
            <p className="text-xs text-muted-foreground">{user?.email}</p>
          </div>
          <div className="w-9 h-9 rounded-xl bg-gradient-to-br from-primary/30 to-purple-500/20 border border-primary/20 flex items-center justify-center text-primary font-semibold text-xs">
            {initials}
          </div>
        </div>
      </div>
    </header>
  );
};

export default Topbar;
