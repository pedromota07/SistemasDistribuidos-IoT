import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { ErroApi } from "./api/cliente";
import { App } from "./App";
import { ProvedorSessao } from "./sessao/ContextoSessao";
import "./estilos/global.css";

const clienteConsultas = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      // Erros de autorização, validação e configuração não melhoram repetindo a requisição.
      retry: (tentativas, erro) => !(erro instanceof ErroApi && erro.estado >= 400 && erro.estado < 500) && tentativas < 1,
    },
  },
});

createRoot(document.getElementById("raiz")!).render(
  <StrictMode>
    <QueryClientProvider client={clienteConsultas}>
      <BrowserRouter>
        <ProvedorSessao>
          <App />
        </ProvedorSessao>
      </BrowserRouter>
    </QueryClientProvider>
  </StrictMode>,
);
