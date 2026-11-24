import { clsx } from "clsx";
import {
  AlertTriangle, CheckCircle2, CircleDashed, CircleSlash, Info, Loader2, XCircle, type LucideIcon,
} from "lucide-react";
import type { ButtonHTMLAttributes, InputHTMLAttributes, ReactNode, SelectHTMLAttributes } from "react";
import { forwardRef } from "react";
import { ErroApi } from "../api/cliente";
import type { RotuloEstado, Tom } from "../util/rotulos";

const ESTILO_TOM: Record<Tom, string> = {
  neutro: "border-slate-300 bg-slate-100 text-slate-700",
  sucesso: "border-emerald-300 bg-emerald-50 text-emerald-800",
  atencao: "border-amber-300 bg-amber-50 text-amber-900",
  erro: "border-red-300 bg-red-50 text-red-800",
  info: "border-sky-300 bg-sky-50 text-sky-800",
};

const ICONE_TOM: Record<Tom, LucideIcon> = {
  neutro: CircleDashed, sucesso: CheckCircle2, atencao: AlertTriangle, erro: XCircle, info: Loader2,
};

export function Selo({ rotulo, titulo }: { rotulo: RotuloEstado | undefined; titulo?: string }) {
  const dados = rotulo ?? { texto: "Desconhecido", tom: "neutro" as Tom };
  const Icone = ICONE_TOM[dados.tom];
  return (
    <span title={titulo} className={clsx("inline-flex items-center gap-1 whitespace-nowrap rounded border px-1.5 py-0.5 text-xs font-medium", ESTILO_TOM[dados.tom])}>
      <Icone aria-hidden className={clsx("h-3.5 w-3.5", dados.tom === "info" && "animate-spin")} />
      {dados.texto}
    </span>
  );
}

export function Secao({ titulo, acoes, children, className }: { titulo?: ReactNode; acoes?: ReactNode; children: ReactNode; className?: string }) {
  return (
    <section className={clsx("rounded-md border border-slate-200 bg-white", className)}>
      {(titulo || acoes) && (
        <header className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-200 px-4 py-2.5">
          {titulo && <h2 className="text-sm font-semibold text-slate-800">{titulo}</h2>}
          {acoes && <div className="flex flex-wrap items-center gap-2">{acoes}</div>}
        </header>
      )}
      <div className="p-4">{children}</div>
    </section>
  );
}

export function Cabecalho({ titulo, descricao, acoes }: { titulo: string; descricao?: ReactNode; acoes?: ReactNode }) {
  return (
    <div className="mb-4 flex flex-wrap items-end justify-between gap-3">
      <div>
        <h1 className="text-lg font-semibold text-slate-900">{titulo}</h1>
        {descricao && <p className="mt-0.5 text-sm text-slate-600">{descricao}</p>}
      </div>
      {acoes && <div className="flex flex-wrap items-center gap-2">{acoes}</div>}
    </div>
  );
}

type VarianteBotao = "primario" | "secundario" | "perigo" | "fantasma";

const ESTILO_BOTAO: Record<VarianteBotao, string> = {
  primario: "bg-destaque text-white hover:bg-destaque-escuro border-transparent",
  secundario: "bg-white text-slate-800 hover:bg-slate-50 border-slate-300",
  perigo: "bg-white text-red-700 hover:bg-red-50 border-red-300",
  fantasma: "bg-transparent text-slate-700 hover:bg-slate-100 border-transparent",
};

export const Botao = forwardRef<HTMLButtonElement, ButtonHTMLAttributes<HTMLButtonElement> & { variante?: VarianteBotao; carregando?: boolean }>(
  function Botao({ variante = "secundario", carregando, className, children, disabled, ...resto }, ref) {
    return (
      <button ref={ref} disabled={disabled || carregando}
        className={clsx("inline-flex items-center justify-center gap-1.5 rounded border px-3 py-1.5 text-sm font-medium transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-destaque disabled:cursor-not-allowed disabled:opacity-50", ESTILO_BOTAO[variante], className)}
        {...resto}>
        {carregando && <Loader2 aria-hidden className="h-4 w-4 animate-spin" />}
        {children}
      </button>
    );
  });

export function Rotulo({ texto, children, erro, ajuda }: { texto: string; children: ReactNode; erro?: string; ajuda?: string }) {
  return (
    <div className="flex flex-col gap-1 text-sm">
      {/* Ajuda e erro fora do <label>: o nome acessível do campo é só o texto do rótulo. */}
      <label className="flex flex-col gap-1">
        <span className="font-medium text-slate-700">{texto}</span>
        {children}
      </label>
      {ajuda && !erro && <span className="text-xs text-slate-500">{ajuda}</span>}
      {erro && <span role="alert" className="text-xs text-red-700">{erro}</span>}
    </div>
  );
}

const ESTILO_CAMPO = "rounded border border-slate-300 bg-white px-2.5 py-1.5 text-sm text-slate-900 focus:border-destaque focus:outline-none focus:ring-1 focus:ring-destaque disabled:bg-slate-100";

export const Entrada = forwardRef<HTMLInputElement, InputHTMLAttributes<HTMLInputElement>>(function Entrada({ className, ...resto }, ref) {
  return <input ref={ref} className={clsx(ESTILO_CAMPO, className)} {...resto} />;
});

export const Selecao = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement>>(function Selecao({ className, children, ...resto }, ref) {
  return <select ref={ref} className={clsx(ESTILO_CAMPO, className)} {...resto}>{children}</select>;
});

export function Carregando({ texto = "Carregando…" }: { texto?: string }) {
  return (
    <div role="status" className="flex items-center gap-2 py-6 text-sm text-slate-600">
      <Loader2 aria-hidden className="h-4 w-4 animate-spin" /> {texto}
    </div>
  );
}

export function Vazio({ titulo, detalhe, icone: Icone = CircleSlash }: { titulo: string; detalhe?: ReactNode; icone?: LucideIcon }) {
  return (
    <div className="flex flex-col items-center gap-1 py-8 text-center">
      <Icone aria-hidden className="h-5 w-5 text-slate-400" />
      <p className="text-sm font-medium text-slate-700">{titulo}</p>
      {detalhe && <p className="max-w-md text-xs text-slate-500">{detalhe}</p>}
    </div>
  );
}

export function Aviso({ tom = "info", titulo, children }: { tom?: Tom; titulo?: string; children?: ReactNode }) {
  const Icone = tom === "erro" ? XCircle : tom === "atencao" ? AlertTriangle : tom === "sucesso" ? CheckCircle2 : Info;
  return (
    <div role={tom === "erro" ? "alert" : "status"} className={clsx("flex gap-2 rounded border px-3 py-2 text-sm", ESTILO_TOM[tom])}>
      <Icone aria-hidden className="mt-0.5 h-4 w-4 shrink-0" />
      <div>
        {titulo && <p className="font-medium">{titulo}</p>}
        {children && <div className="text-[13px]">{children}</div>}
      </div>
    </div>
  );
}

export function FalhaConsulta({ erro, descricao }: { erro: unknown; descricao?: (erro: ErroApi) => string | null }) {
  if (!(erro instanceof ErroApi)) {
    return <Aviso tom="erro" titulo="Falha ao consultar a API">Verifique a conexão e tente novamente.</Aviso>;
  }
  const texto = descricao?.(erro) ?? erro.message;
  return (
    <Aviso tom={erro.estado === 503 && erro.codigo === "origem_nao_configurada" ? "atencao" : "erro"} titulo={texto}>
      <span className="font-mono text-xs">
        HTTP {erro.estado}{erro.codigo ? ` · ${erro.codigo}` : ""}{erro.identificador ? ` · requisição ${erro.identificador}` : ""}
      </span>
    </Aviso>
  );
}

export function Metrica({ rotulo, valor, detalhe }: { rotulo: string; valor: ReactNode; detalhe?: ReactNode }) {
  return (
    <div className="rounded-md border border-slate-200 bg-white px-4 py-3">
      <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{rotulo}</p>
      <p className="mt-1 text-2xl font-semibold tabular-nums text-slate-900">{valor}</p>
      {detalhe && <p className="mt-0.5 text-xs text-slate-500">{detalhe}</p>}
    </div>
  );
}

export function ListaDefinicao({ itens }: { itens: [string, ReactNode][] }) {
  return (
    <dl className="grid grid-cols-1 gap-x-4 gap-y-2 text-sm sm:grid-cols-[minmax(9rem,auto)_1fr]">
      {itens.map(([termo, valor]) => (
        <div key={termo} className="contents">
          <dt className="text-slate-500">{termo}</dt>
          <dd className="break-words text-slate-900">{valor}</dd>
        </div>
      ))}
    </dl>
  );
}
