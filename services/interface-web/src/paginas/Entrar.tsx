import { zodResolver } from "@hookform/resolvers/zod";
import { Activity } from "lucide-react";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { Navigate, useLocation } from "react-router-dom";
import { z } from "zod";
import { ErroApi } from "../api/cliente";
import { Aviso, Botao, Entrada, Rotulo } from "../componentes/base";
import { useSessao } from "../sessao/ContextoSessao";

// Mesmas regras da API (EntradaLogin): login normalizado e senha de 1 a 72 bytes.
export const esquemaLogin = z.object({
  nome_usuario: z.string().trim().toLowerCase()
    .regex(/^[a-z0-9_.-]{3,64}$/, "Use de 3 a 64 caracteres: letras, números, ponto, hífen ou sublinhado."),
  senha: z.string().min(1, "Informe a senha.")
    .refine((valor) => new TextEncoder().encode(valor).length <= 72, "Senha acima de 72 bytes."),
});

type DadosLogin = z.infer<typeof esquemaLogin>;

export function Entrar() {
  const { usuario, entrar, motivoSaida } = useSessao();
  const local = useLocation();
  const [erro, definirErro] = useState<string | null>(null);
  const { register, handleSubmit, formState: { errors, isSubmitting } } = useForm<DadosLogin>({
    resolver: zodResolver(esquemaLogin),
  });

  if (usuario) {
    const destino = (local.state as { de?: string } | null)?.de ?? "/";
    return <Navigate to={destino} replace />;
  }

  const enviar = handleSubmit(async (dados) => {
    definirErro(null);
    try {
      await entrar(dados.nome_usuario, dados.senha);
    } catch (falha) {
      if (falha instanceof ErroApi && falha.estado === 401) definirErro("Usuário ou senha inválidos, ou conta desativada.");
      else if (falha instanceof ErroApi && falha.estado === 429) definirErro(`Muitas tentativas. Aguarde ${falha.tentarApos ?? 60} s.`);
      else if (falha instanceof ErroApi) definirErro(falha.message);
      else definirErro("Não foi possível contatar a API.");
    }
  });

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-100 p-4">
      <div className="w-full max-w-sm rounded-md border border-slate-200 bg-white p-6 shadow-sm">
        <div className="mb-5 flex items-center gap-2">
          <Activity aria-hidden className="h-5 w-5 text-destaque" />
          <h1 className="text-base font-semibold text-slate-900">Monitoramento Agrícola</h1>
        </div>
        {motivoSaida === "expirada" && (
          <div className="mb-4"><Aviso tom="atencao" titulo="Sessão expirada">Entre novamente para continuar.</Aviso></div>
        )}
        <form onSubmit={enviar} noValidate className="flex flex-col gap-3">
          <Rotulo texto="Usuário" erro={errors.nome_usuario?.message}>
            <Entrada autoComplete="username" autoFocus {...register("nome_usuario")} aria-invalid={Boolean(errors.nome_usuario)} />
          </Rotulo>
          <Rotulo texto="Senha" erro={errors.senha?.message}>
            <Entrada type="password" autoComplete="current-password" {...register("senha")} aria-invalid={Boolean(errors.senha)} />
          </Rotulo>
          {erro && <Aviso tom="erro" titulo={erro} />}
          <Botao type="submit" variante="primario" carregando={isSubmitting} className="mt-1">Entrar</Botao>
        </form>
        <p className="mt-4 text-xs text-slate-500">A sessão dura até 15 minutos e não é mantida após recarregar a página.</p>
      </div>
    </div>
  );
}
