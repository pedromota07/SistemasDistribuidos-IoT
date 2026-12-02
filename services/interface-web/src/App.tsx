import { lazy, Suspense, type ReactNode } from "react";
import { Navigate, Route, Routes, useLocation } from "react-router-dom";
import type { Papel } from "./api/tipos";
import { Carregando, Vazio } from "./componentes/base";
import { Layout } from "./componentes/Layout";
import { DetalheFotografia } from "./paginas/DetalheFotografia";
import { Entrar } from "./paginas/Entrar";
import { EstadoOperacional } from "./paginas/EstadoOperacional";
import { Fotografias } from "./paginas/Fotografias";
import { Usuarios } from "./paginas/Usuarios";
import { VisaoGeral } from "./paginas/VisaoGeral";
import { useSessao } from "./sessao/ContextoSessao";

// Páginas com gráficos (ECharts) carregadas sob demanda para reduzir o pacote inicial.
const Sensores = lazy(() => import("./paginas/Sensores").then((m) => ({ default: m.Sensores })));
const HistoricoIntegrado = lazy(() => import("./paginas/HistoricoIntegrado").then((m) => ({ default: m.HistoricoIntegrado })));

export function RotaProtegida({ children, papel }: { children: ReactNode; papel?: Papel }) {
  const { usuario } = useSessao();
  const local = useLocation();
  if (!usuario) return <Navigate to="/entrar" replace state={{ de: local.pathname + local.search }} />;
  if (papel && usuario.papel !== papel) {
    return <Vazio titulo="Acesso restrito" detalhe="Esta área é exclusiva de administradores." />;
  }
  return <>{children}</>;
}

export function App() {
  return (
    <Routes>
      <Route path="/entrar" element={<Entrar />} />
      <Route element={<RotaProtegida><Layout /></RotaProtegida>}>
        <Route index element={<VisaoGeral />} />
        <Route path="sensores" element={<Suspense fallback={<Carregando />}><Sensores /></Suspense>} />
        <Route path="fotografias" element={<Fotografias />} />
        <Route path="fotografias/:fotoId" element={<DetalheFotografia />} />
        <Route path="historico" element={<Suspense fallback={<Carregando />}><HistoricoIntegrado /></Suspense>} />
        {/* "/usuarios" é rota da API (proxy do Nginx); a tela usa "/contas" para não colidir. */}
        <Route path="contas" element={<RotaProtegida papel="administrador"><Usuarios /></RotaProtegida>} />
        <Route path="sistema" element={<RotaProtegida papel="administrador"><EstadoOperacional /></RotaProtegida>} />
        <Route path="*" element={<Vazio titulo="Página não encontrada" />} />
      </Route>
    </Routes>
  );
}
