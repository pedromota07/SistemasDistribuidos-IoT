import { clsx } from "clsx";
import { Activity, Gauge, History, Images, LogOut, Menu, Server, Thermometer, Users, X } from "lucide-react";
import { useEffect, useState } from "react";
import { NavLink, Outlet, useLocation } from "react-router-dom";
import { useSessao } from "../sessao/ContextoSessao";
import { FUSO_LOCAL } from "../util/datas";

interface ItemMenu {
  caminho: string;
  texto: string;
  icone: typeof Gauge;
  somenteAdministrador?: boolean;
}

export const MENU: ItemMenu[] = [
  { caminho: "/", texto: "Visão geral", icone: Gauge },
  { caminho: "/sensores", texto: "Sensores", icone: Thermometer },
  { caminho: "/fotografias", texto: "Fotografias", icone: Images },
  { caminho: "/historico", texto: "Histórico integrado", icone: History },
  { caminho: "/contas", texto: "Usuários", icone: Users, somenteAdministrador: true },
  { caminho: "/sistema", texto: "Estado operacional", icone: Server, somenteAdministrador: true },
];

function RelogioSessao({ expiraEm }: { expiraEm: number | null }) {
  const [agora, definirAgora] = useState(Date.now());
  useEffect(() => {
    const intervalo = window.setInterval(() => definirAgora(Date.now()), 15_000);
    return () => window.clearInterval(intervalo);
  }, []);
  if (!expiraEm) return null;
  const minutos = Math.max(0, Math.ceil((expiraEm - agora) / 60_000));
  return (
    <span className={clsx("text-xs tabular-nums", minutos <= 2 ? "font-medium text-amber-700" : "text-slate-500")}
      title="A sessão expira e exige novo login; não há renovação automática.">
      Sessão: {minutos} min
    </span>
  );
}

export function Layout() {
  const { usuario, sair, expiraEm } = useSessao();
  const [menuAberto, definirMenuAberto] = useState(false);
  const local = useLocation();
  useEffect(() => definirMenuAberto(false), [local.pathname]);
  const itens = MENU.filter((item) => !item.somenteAdministrador || usuario?.papel === "administrador");

  return (
    <div className="flex min-h-screen">
      <a href="#conteudo" className="sr-only focus:not-sr-only focus:absolute focus:left-2 focus:top-2 focus:z-50 focus:rounded focus:bg-white focus:px-3 focus:py-2">Ir para o conteúdo</a>
      <aside className={clsx(
        "fixed inset-y-0 left-0 z-40 w-60 shrink-0 border-r border-slate-800 bg-slate-900 text-slate-200 transition-transform lg:static lg:translate-x-0",
        menuAberto ? "translate-x-0" : "-translate-x-full",
      )}>
        <div className="flex h-14 items-center justify-between border-b border-slate-800 px-4">
          <span className="flex items-center gap-2 text-sm font-semibold text-white">
            <Activity aria-hidden className="h-4 w-4 text-sky-300" /> Monitoramento Agrícola
          </span>
          <button className="rounded p-1 text-slate-300 hover:bg-slate-800 lg:hidden" onClick={() => definirMenuAberto(false)} aria-label="Fechar menu">
            <X className="h-4 w-4" />
          </button>
        </div>
        <nav aria-label="Navegação principal" className="flex flex-col gap-0.5 p-2">
          {itens.map(({ caminho, texto, icone: Icone }) => (
            <NavLink key={caminho} to={caminho} end={caminho === "/"}
              className={({ isActive }) => clsx(
                "flex items-center gap-2.5 rounded px-3 py-2 text-sm",
                isActive ? "bg-slate-800 font-medium text-white" : "text-slate-300 hover:bg-slate-800/60 hover:text-white",
              )}>
              <Icone aria-hidden className="h-4 w-4" /> {texto}
            </NavLink>
          ))}
        </nav>
      </aside>
      {menuAberto && <div className="fixed inset-0 z-30 bg-slate-900/40 lg:hidden" onClick={() => definirMenuAberto(false)} aria-hidden />}
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="sticky top-0 z-20 flex h-14 items-center justify-between gap-3 border-b border-slate-200 bg-white px-4">
          <button className="rounded p-1.5 text-slate-700 hover:bg-slate-100 lg:hidden" onClick={() => definirMenuAberto(true)} aria-label="Abrir menu">
            <Menu className="h-5 w-5" />
          </button>
          <span className="hidden text-xs text-slate-500 sm:inline">Horários exibidos em {FUSO_LOCAL}</span>
          <div className="ml-auto flex items-center gap-3">
            <RelogioSessao expiraEm={expiraEm} />
            <span className="text-sm text-slate-700">
              <span className="font-medium">{usuario?.nome_usuario}</span>
              <span className="ml-1.5 rounded bg-slate-100 px-1.5 py-0.5 text-xs text-slate-600">{usuario?.papel}</span>
            </span>
            <button onClick={() => sair("manual")} className="inline-flex items-center gap-1 rounded px-2 py-1 text-sm text-slate-600 hover:bg-slate-100 hover:text-slate-900">
              <LogOut aria-hidden className="h-4 w-4" /> Sair
            </button>
          </div>
        </header>
        <main id="conteudo" className="mx-auto w-full max-w-7xl flex-1 p-4 lg:p-6">
          <Outlet />
        </main>
      </div>
    </div>
  );
}
