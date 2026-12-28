import { useState, useEffect } from 'react';
import { Link, useLocation, useNavigate } from 'react-router-dom';
import {
  Cpu,
  Home,
  MessageSquare,
  Settings,
  BarChart3,
  Boxes,
  Power,
  Menu,
  X,
  Search,
  Server,
  LogOut,
} from 'lucide-react';
import { useModelStore } from '@/store';
import { useWebSocket } from '@/hooks/useWebSocket';
import TerminalDrawer from './TerminalDrawer';
import { useT } from '@/lib/i18n';
import { useTheme } from '@/lib/theme';
import { usePoll } from '@/hooks/usePoll';
import { healthApi } from '@/lib/api';

const navigation = [
  { name: 'nav.home', href: '/', icon: Home },
  { name: 'nav.farm', href: '/farm', icon: Server },
  { name: 'nav.runner', href: '/runner', icon: Cpu },
  { name: 'nav.ggufHub', href: '/hub', icon: Search },
  { name: 'nav.playground', href: '/playground', icon: MessageSquare },
  { name: 'nav.quantize', href: '/quantize', icon: Boxes },
  { name: 'nav.settings', href: '/settings', icon: Settings },
];

export default function Dashboard({ children, authRequired, onLogout }) {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const { setActiveProcesses, hardware, setHardware } = useModelStore();
  const location = useLocation();
  const { t, lang, setLang } = useT();
  const theme = useTheme((s) => s.theme);
  const [online, setOnline] = useState(null); // null: henüz yanıt yok
  usePoll(
    () => healthApi.check().then((r) => setOnline(r.data.status === 'online'), () => setOnline(false)),
    5000
  );

  // WS: Processes
  useWebSocket('/ws/processes', (data) => {
    if (data.type === 'process_list') {
      setActiveProcesses(data.data);
    }
  });

  // WS: Hardware
  useWebSocket('/ws/hardware', (data) => {
    if (data.type === 'hardware') {
      setHardware(data.data);
    }
  });

  return (
    <div className="app h-screen flex flex-col overflow-hidden bg-background">
      <div className="flex flex-1 overflow-hidden">
        {/* Mobile sidebar overlay */}
        <div
          className={`fixed inset-0 flex z-40 lg:hidden ${
            sidebarOpen ? '' : 'pointer-events-none'
          }`}
        >
          <div
            className={`fixed inset-0 bg-black/60 transition-opacity ${
              sidebarOpen ? 'opacity-100' : 'opacity-0'
            }`}
            onClick={() => setSidebarOpen(false)}
          />
          <div
            className={`relative flex-1 flex flex-col max-w-xs w-full bg-card transition-transform ${
              sidebarOpen ? 'translate-x-0' : '-translate-x-full'
            }`}
          >
            <div className="absolute top-0 right-0 -mr-12 pt-2">
              <button
                className="ml-1 flex items-center justify-center h-10 w-10 rounded-full focus:outline-none"
                onClick={() => setSidebarOpen(false)}
              >
                <X className="h-6 w-6 text-white" />
              </button>
            </div>
            <Sidebar currentPath={location.pathname} />
          </div>
        </div>

        {/* Desktop sidebar: Kontrol odası'nda dar simge şeridi, Gün ışığı'nda yok (üstte sekmeler) */}
        {theme !== 'daylight' && (
          <div className="hidden lg:flex lg:flex-shrink-0">
            {theme === 'control' ? (
              <nav className="relative z-20 flex w-16 flex-col items-center gap-1 border-r border-border bg-card py-3">
                <NavLinks currentPath={location.pathname} kind="rail" />
              </nav>
            ) : (
              <div className="side flex flex-col w-64 border-r border-border bg-card">
                <Sidebar currentPath={location.pathname} />
              </div>
            )}
          </div>
        )}

        {/* Main content */}
        <div className="flex flex-col w-0 flex-1 overflow-hidden">
          {/* Top bar with hardware telemetry */}
          <div className="head relative z-10 flex-shrink-0 flex h-16 bg-card border-b border-border shadow-sm">
            <button
              className="px-4 border-r border-border text-muted-foreground focus:outline-none lg:hidden"
              onClick={() => setSidebarOpen(true)}
            >
              <Menu className="h-6 w-6" />
            </button>
            {(theme === 'daylight' || theme === 'control') && (
              <div className="hidden items-center pl-4 lg:flex"><Brand /></div>
            )}
            <div className="flex-1 min-w-0 px-2 sm:px-4 flex items-center justify-between gap-2 sm:gap-4">
              <div className="flex items-center gap-2 sm:gap-4 text-xs font-medium text-muted-foreground">
                <div className="flex items-center gap-1.5">
                  <BarChart3 className="hidden h-4 w-4 sm:block" />
                  <span>CPU {hardware.cpu_percent}%</span>
                </div>
                <div className="border-l border-border h-4" />
                <span>RAM {hardware.ram_percent}%</span>
                {hardware.vram_percent != null && hardware.gpu_backend !== 'ROCm/UMA' && (
                  <>
                    <div className="border-l border-border h-4" />
                    <span title={hardware.gpu_backend || undefined}>
                      {hardware.gpu_backend === 'ROCm/UMA' ? 'UMA' : 'VRAM'} {hardware.vram_percent}%
                    </span>
                  </>
                )}
                {hardware.gpu_util !== null && hardware.gpu_util !== undefined && (
                  <>
                    <div className="border-l border-border h-4" />
                    <span title={hardware.gpu_name || undefined}>GPU {hardware.gpu_util}%</span>
                  </>
                )}
                {hardware.gpu_temp !== null && hardware.gpu_temp !== undefined && (
                  <>
                    <div className="border-l border-border h-4" />
                    <span>{hardware.gpu_temp}°C</span>
                  </>
                )}
              </div>
              <div className="flex items-center gap-2">
                <div className="flex items-center border rounded-md overflow-hidden text-xs font-medium" title={t('dash.langSwitch')}>
                  {['en', 'tr'].map((l) => (
                    <button
                      key={l}
                      onClick={() => setLang(l)}
                      className={`px-2 py-1.5 transition-colors ${
                        lang === l ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-accent'
                      }`}
                    >
                      {l.toUpperCase()}
                    </button>
                  ))}
                </div>
                {online !== null && (
                  <div role="status" className="hidden px-3 py-1.5 text-sm sm:flex items-center gap-2">
                    <Power className={`h-4 w-4 ${online ? 'text-success' : 'text-destructive'}`} />
                    <span>{t(online ? 'dash.engineOnline' : 'dash.engineOffline')}</span>
                  </div>
                )}
                {authRequired && (
                  <button
                    onClick={onLogout}
                    title={t('auth.logout')}
                    className="px-3 py-1.5 border rounded-md text-sm hover:bg-accent flex items-center gap-2 transition-colors"
                  >
                    <LogOut className="h-4 w-4" />
                    <span className="hidden sm:inline">{t('auth.logout')}</span>
                  </button>
                )}
              </div>
            </div>
          </div>

          {theme === 'daylight' && (
            <nav className="hidden flex-shrink-0 gap-1 border-b border-border bg-card px-2 lg:flex">
              <NavLinks currentPath={location.pathname} kind="tabs" />
            </nav>
          )}

          <main className="flex-1 relative overflow-y-auto focus:outline-none">
            <div className="page py-6 px-4 sm:px-6 lg:px-8 max-w-7xl mx-auto">{children}</div>
          </main>
        </div>
      </div>

      {/* MODÜL F: Canlı Terminal Drawer */}
      <TerminalDrawer />
    </div>
  );
}

const Brand = () => (
  <h1 className="text-xl font-black tracking-tighter text-foreground">
    llama<span className="text-primary">.</span>manager
  </h1>
);

// Bağlantı görünümü: yan menü, simge şeridi (ad ipucu olarak çıkar), üst sekmeler
const NAV = {
  side: {
    link: 'px-3 py-2 rounded-lg',
    on: 'bg-primary text-primary-foreground shadow-lg shadow-primary/20',
    off: 'text-muted-foreground hover:bg-accent hover:text-foreground',
    icon: 'mr-3 h-4 w-4',
  },
  rail: {
    link: 'relative h-11 w-11 justify-center rounded-md',
    on: 'bg-primary text-primary-foreground',
    off: 'text-muted-foreground hover:bg-accent hover:text-foreground',
    icon: 'h-5 w-5',
    label: 'pointer-events-none absolute left-full ml-3 whitespace-nowrap rounded-md border border-border bg-card px-2 py-1 text-foreground opacity-0 shadow-lg group-hover:opacity-100 group-focus-visible:opacity-100',
  },
  tabs: {
    link: 'h-11 px-3 border-b-2',
    on: 'border-primary text-primary',
    off: 'border-transparent text-muted-foreground hover:text-foreground',
    icon: 'mr-2 h-4 w-4',
  },
};

function NavLinks({ currentPath, kind }) {
  const { t } = useT();
  const style = NAV[kind];
  return navigation.map((item) => {
    const isActive = currentPath === item.href;
    const Icon = item.icon;
    return (
      <Link
        key={item.href}
        to={item.href}
        aria-current={isActive ? 'page' : undefined}
        className={`group flex items-center text-sm font-medium transition-all duration-200 ${style.link} ${isActive ? style.on : style.off}`}
      >
        <Icon className={`flex-shrink-0 ${style.icon}`} />
        <span className={style.label}>{t(item.name)}</span>
      </Link>
    );
  });
}

function Sidebar({ currentPath }) {
  return (
    <div className="flex flex-col flex-grow pt-5 pb-4 overflow-y-auto">
      <div className="flex items-center flex-shrink-0 px-4 mb-8">
        <div>
          <Brand />
          <p className="tagline text-[10px] font-bold text-muted-foreground uppercase tracking-widest leading-none">
            llama.cpp process studio
          </p>
        </div>
      </div>
      <nav className="flex-1 px-3 space-y-1">
        <NavLinks currentPath={currentPath} kind="side" />
      </nav>
    </div>
  );
}
