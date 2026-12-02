import { zodResolver } from "@hookform/resolvers/zod";
import * as Dialog from "@radix-ui/react-dialog";
import { UserPlus, X } from "lucide-react";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import { ErroApi } from "../api/cliente";
import { useAlterarUsuario, useCriarUsuario, useUsuarios } from "../api/consultas";
import type { Papel, Usuario } from "../api/tipos";
import { Aviso, Botao, Cabecalho, Carregando, Entrada, FalhaConsulta, Metrica, Rotulo, Secao, Selecao, Selo, Vazio } from "../componentes/base";
import { useSessao } from "../sessao/ContextoSessao";
import { formatarInstante } from "../util/datas";

// Mesmas regras de CriacaoUsuario na API.
export const esquemaCriacao = z.object({
  nome_usuario: z.string().trim().toLowerCase()
    .regex(/^[a-z0-9_.-]{3,64}$/, "Use de 3 a 64 caracteres: letras, números, ponto, hífen ou sublinhado."),
  senha: z.string().min(12, "A senha precisa ter ao menos 12 caracteres.")
    .refine((valor) => new TextEncoder().encode(valor).length <= 72, "Senha acima de 72 bytes."),
  confirmacao: z.string(),
  papel: z.enum(["cliente", "administrador"]),
}).refine((dados) => dados.senha === dados.confirmacao, { path: ["confirmacao"], message: "As senhas não conferem." });

type DadosCriacao = z.infer<typeof esquemaCriacao>;

function CriarUsuario() {
  const [aberto, definirAberto] = useState(false);
  const [erro, definirErro] = useState<string | null>(null);
  const criar = useCriarUsuario();
  const { register, handleSubmit, reset, formState: { errors } } = useForm<DadosCriacao>({
    resolver: zodResolver(esquemaCriacao), defaultValues: { papel: "cliente" },
  });
  const enviar = handleSubmit(async ({ nome_usuario, senha, papel }) => {
    definirErro(null);
    try {
      await criar.mutateAsync({ nome_usuario, senha, papel });
      reset({ papel: "cliente", nome_usuario: "", senha: "", confirmacao: "" });
      definirAberto(false);
    } catch (falha) {
      definirErro(falha instanceof ErroApi ? falha.message : "Falha ao criar a conta.");
    }
  });
  return (
    <Dialog.Root open={aberto} onOpenChange={definirAberto}>
      <Dialog.Trigger asChild><Botao variante="primario"><UserPlus aria-hidden className="h-4 w-4" /> Nova conta</Botao></Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-slate-900/40" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-50 w-[min(26rem,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 rounded-md border border-slate-200 bg-white p-5 shadow-lg">
          <div className="mb-3 flex items-center justify-between">
            <Dialog.Title className="text-base font-semibold">Nova conta</Dialog.Title>
            <Dialog.Close asChild><button className="rounded p-1 hover:bg-slate-100" aria-label="Fechar"><X className="h-4 w-4" /></button></Dialog.Close>
          </div>
          <Dialog.Description className="sr-only">Cadastro de usuário com papel cliente ou administrador.</Dialog.Description>
          <form onSubmit={enviar} noValidate className="flex flex-col gap-3">
            <Rotulo texto="Usuário" erro={errors.nome_usuario?.message}><Entrada autoComplete="off" {...register("nome_usuario")} /></Rotulo>
            <Rotulo texto="Senha" erro={errors.senha?.message} ajuda="Mínimo de 12 caracteres."><Entrada type="password" autoComplete="new-password" {...register("senha")} /></Rotulo>
            <Rotulo texto="Confirmar senha" erro={errors.confirmacao?.message}><Entrada type="password" autoComplete="new-password" {...register("confirmacao")} /></Rotulo>
            <Rotulo texto="Papel">
              <Selecao {...register("papel")}><option value="cliente">Cliente (consulta)</option><option value="administrador">Administrador</option></Selecao>
            </Rotulo>
            {erro && <Aviso tom="erro" titulo={erro} />}
            <Botao type="submit" variante="primario" carregando={criar.isPending}>Criar conta</Botao>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function AcoesUsuario({ usuario, proprio }: { usuario: Usuario; proprio: boolean }) {
  const alterar = useAlterarUsuario();
  const [erro, definirErro] = useState<string | null>(null);
  if (proprio) return <span className="text-xs text-slate-500">Sua conta</span>;
  const aplicar = async (ativo: boolean, papel: Papel, confirmacao: string) => {
    if (!window.confirm(confirmacao)) return;
    definirErro(null);
    try {
      await alterar.mutateAsync({ identificador: usuario.identificador, dados: { ativo, papel } });
    } catch (falha) {
      definirErro(falha instanceof ErroApi ? falha.message : "Falha na alteração.");
    }
  };
  return (
    <div className="flex flex-wrap items-center justify-end gap-1">
      <Botao type="button" variante={usuario.ativo ? "perigo" : "secundario"} className="px-2 py-1 text-xs" disabled={alterar.isPending}
        onClick={() => aplicar(!usuario.ativo, usuario.papel, `${usuario.ativo ? "Desativar" : "Reativar"} a conta ${usuario.nome_usuario}? Sessões abertas são encerradas.`)}>
        {usuario.ativo ? "Desativar" : "Reativar"}
      </Botao>
      <Botao type="button" className="px-2 py-1 text-xs" disabled={alterar.isPending}
        onClick={() => { const papel: Papel = usuario.papel === "cliente" ? "administrador" : "cliente"; aplicar(usuario.ativo, papel, `Alterar o papel de ${usuario.nome_usuario} para ${papel}?`); }}>
        Tornar {usuario.papel === "cliente" ? "administrador" : "cliente"}
      </Botao>
      {erro && <span role="alert" className="w-full text-right text-xs text-red-700">{erro}</span>}
    </div>
  );
}

export function Usuarios() {
  const { usuario: atual } = useSessao();
  const [filtros, definirFiltros] = useState<{ papel?: string; ativo?: string }>({});
  const consulta = useUsuarios(filtros);
  const usuarios = consulta.data?.pages.flatMap((pagina) => pagina.itens) ?? [];
  const semFiltro = !filtros.papel && !filtros.ativo && !consulta.hasNextPage;

  return (
    <>
      <Cabecalho titulo="Usuários" acoes={<CriarUsuario />} />
      {semFiltro && consulta.isSuccess && (
        <div className="mb-4 grid grid-cols-2 gap-3 lg:grid-cols-4">
          <Metrica rotulo="Contas" valor={usuarios.length} />
          <Metrica rotulo="Ativas" valor={usuarios.filter((u) => u.ativo).length} />
          <Metrica rotulo="Administradores" valor={usuarios.filter((u) => u.papel === "administrador").length} />
          <Metrica rotulo="Clientes" valor={usuarios.filter((u) => u.papel === "cliente").length} />
        </div>
      )}
      <Secao acoes={(
        <>
          <Selecao aria-label="Filtrar papel" value={filtros.papel ?? ""} onChange={(e) => definirFiltros({ ...filtros, papel: e.target.value || undefined })}>
            <option value="">Todos os papéis</option><option value="administrador">Administradores</option><option value="cliente">Clientes</option>
          </Selecao>
          <Selecao aria-label="Filtrar situação" value={filtros.ativo ?? ""} onChange={(e) => definirFiltros({ ...filtros, ativo: e.target.value || undefined })}>
            <option value="">Todas as situações</option><option value="true">Ativas</option><option value="false">Desativadas</option>
          </Selecao>
        </>
      )}>
        {consulta.isPending && <Carregando />}
        {consulta.isError && <FalhaConsulta erro={consulta.error} />}
        {consulta.isSuccess && usuarios.length === 0 && <Vazio titulo="Nenhuma conta encontrada" />}
        {usuarios.length > 0 && (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[720px] text-sm">
              <thead className="text-left text-xs uppercase tracking-wide text-slate-500">
                <tr><th className="pb-2 font-medium">Usuário</th><th className="pb-2 font-medium">Papel</th><th className="pb-2 font-medium">Situação</th><th className="pb-2 font-medium">Criada</th><th className="pb-2 font-medium">Atualizada</th><th className="pb-2" /></tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {usuarios.map((usuario) => (
                  <tr key={usuario.identificador}>
                    <td className="py-2 font-medium">{usuario.nome_usuario}</td>
                    <td className="py-2">{usuario.papel === "administrador" ? "Administrador" : "Cliente"}</td>
                    <td className="py-2"><Selo rotulo={usuario.ativo ? { texto: "Ativa", tom: "sucesso" } : { texto: "Desativada", tom: "neutro" }} /></td>
                    <td className="py-2 text-xs">{formatarInstante(usuario.criado_em)}</td>
                    <td className="py-2 text-xs">{formatarInstante(usuario.atualizado_em)}</td>
                    <td className="py-2"><AcoesUsuario usuario={usuario} proprio={usuario.identificador === atual?.identificador} /></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {consulta.hasNextPage && (
          <div className="mt-3 text-center"><Botao type="button" onClick={() => consulta.fetchNextPage()} carregando={consulta.isFetchingNextPage}>Carregar mais</Botao></div>
        )}
      </Secao>
    </>
  );
}
