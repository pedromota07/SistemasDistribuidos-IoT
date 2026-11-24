import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { definirToken, registrarExpiracao, requisitarJson } from "../api/cliente";
import type { Papel, RespostaLogin, Usuario } from "../api/tipos";

export type MotivoSaida = "manual" | "expirada" | null;

interface Sessao {
  usuario: Usuario | null;
  expiraEm: number | null;
  motivoSaida: MotivoSaida;
  entrar: (nomeUsuario: string, senha: string) => Promise<void>;
  sair: (motivo?: MotivoSaida) => void;
  temPapel: (papel: Papel) => boolean;
}

const ContextoSessao = createContext<Sessao | null>(null);

// Token só em memória: recarregar a página exige novo login (decisão documentada; sem refresh token na API).
export function ProvedorSessao({ children }: { children: ReactNode }) {
  const clienteConsultas = useQueryClient();
  const [usuario, definirUsuario] = useState<Usuario | null>(null);
  const [expiraEm, definirExpiraEm] = useState<number | null>(null);
  const [motivoSaida, definirMotivoSaida] = useState<MotivoSaida>(null);
  const temporizador = useRef<number | null>(null);

  const sair = useCallback((motivo: MotivoSaida = "manual") => {
    definirToken(null);
    definirUsuario(null);
    definirExpiraEm(null);
    definirMotivoSaida(motivo);
    if (temporizador.current) window.clearTimeout(temporizador.current);
    clienteConsultas.clear();
  }, [clienteConsultas]);

  useEffect(() => {
    registrarExpiracao(() => sair("expirada"));
    return () => registrarExpiracao(null);
  }, [sair]);

  const entrar = useCallback(async (nomeUsuario: string, senha: string) => {
    const resposta = await requisitarJson<RespostaLogin>("/autenticacao/entrar", {
      method: "POST", corpo: { nome_usuario: nomeUsuario, senha }, anonima: true,
    });
    definirToken(resposta.access_token);
    try {
      const perfil = await requisitarJson<Usuario>("/usuarios/eu");
      const limite = Date.now() + resposta.expires_in * 1000;
      definirUsuario(perfil);
      definirExpiraEm(limite);
      definirMotivoSaida(null);
      if (temporizador.current) window.clearTimeout(temporizador.current);
      temporizador.current = window.setTimeout(() => sair("expirada"), resposta.expires_in * 1000);
    } catch (erro) {
      definirToken(null);
      throw erro;
    }
  }, [sair]);

  const valor = useMemo<Sessao>(() => ({
    usuario, expiraEm, motivoSaida, entrar, sair,
    temPapel: (papel) => usuario?.papel === papel,
  }), [usuario, expiraEm, motivoSaida, entrar, sair]);

  return <ContextoSessao.Provider value={valor}>{children}</ContextoSessao.Provider>;
}

export function useSessao() {
  const sessao = useContext(ContextoSessao);
  if (!sessao) throw new Error("useSessao fora de ProvedorSessao");
  return sessao;
}
