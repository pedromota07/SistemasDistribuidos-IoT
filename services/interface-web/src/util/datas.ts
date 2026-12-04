// UTC internamente; exibição no fuso do navegador com indicação explícita do fuso.

export const FUSO_LOCAL = Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";

const formatoDataHora = new Intl.DateTimeFormat("pt-BR", {
  year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit",
  hour12: false,
});

export function deslocamentoTexto(data: Date) {
  const minutos = -data.getTimezoneOffset();
  const sinal = minutos >= 0 ? "+" : "-";
  const absoluto = Math.abs(minutos);
  return `${sinal}${String(Math.floor(absoluto / 60)).padStart(2, "0")}:${String(absoluto % 60).padStart(2, "0")}`;
}

/** "20/11/2026 09:00:00 (UTC-03:00)" para um instante RFC 3339 com fuso. */
export function formatarInstante(instante: string | null | undefined) {
  if (!instante) return "—";
  const data = new Date(instante);
  if (Number.isNaN(data.getTime())) return "—";
  return `${formatoDataHora.format(data)} (UTC${deslocamentoTexto(data)})`;
}

/** Horário civil do EXIF sem fuso: exibido como está, sem conversão. */
export function formatarHorarioCivil(local: string | null | undefined, offset?: string | null) {
  if (!local) return "—";
  const [data, hora] = local.split("T");
  const [ano, mes, dia] = data.split("-");
  const texto = `${dia}/${mes}/${ano} ${(hora ?? "").slice(0, 8)}`;
  return offset ? `${texto} (UTC${offset})` : `${texto} (fuso não informado)`;
}

export function formatarRelativo(instante: string | null | undefined, agora = Date.now()) {
  if (!instante) return "—";
  const segundos = Math.round((agora - new Date(instante).getTime()) / 1000);
  if (segundos < 0) return "agora";
  if (segundos < 60) return `há ${segundos} s`;
  if (segundos < 3600) return `há ${Math.floor(segundos / 60)} min`;
  if (segundos < 86400) return `há ${Math.floor(segundos / 3600)} h`;
  return `há ${Math.floor(segundos / 86400)} d`;
}

/** Valor de <input type="datetime-local"> (horário local) → RFC 3339 com deslocamento explícito. */
export function localParaRfc3339(valor: string) {
  if (!valor) return null;
  const data = new Date(valor);
  if (Number.isNaN(data.getTime())) return null;
  const ajustada = new Date(data.getTime() - data.getTimezoneOffset() * 60000);
  return `${ajustada.toISOString().slice(0, 19)}${deslocamentoTexto(data)}`;
}

/** Instante do relógio do aparelho em RFC 3339 com milissegundos e deslocamento local explícito. */
export function instanteLocalRfc3339(data: Date) {
  const ajustada = new Date(data.getTime() - data.getTimezoneOffset() * 60000);
  return `${ajustada.toISOString().slice(0, 23)}${deslocamentoTexto(data)}`;
}

/** Instante UTC exibido no horário civil de um deslocamento informado: "02/12/2026 14:03:21 (UTC-03:00)". */
export function formatarInstanteNoDeslocamento(instante: string | null | undefined, offset: string | null | undefined) {
  if (!instante) return "—";
  const correspondencia = /^([+-])(\d{2}):(\d{2})$/.exec(offset ?? "");
  const data = new Date(instante);
  if (!correspondencia || Number.isNaN(data.getTime())) return formatarInstante(instante);
  const minutos = (Number(correspondencia[2]) * 60 + Number(correspondencia[3])) * (correspondencia[1] === "-" ? -1 : 1);
  const civil = new Date(data.getTime() + minutos * 60000).toISOString();
  const [dia, hora] = civil.split("T");
  const [ano, mes, diaMes] = dia.split("-");
  return `${diaMes}/${mes}/${ano} ${hora.slice(0, 8)} (UTC${offset})`;
}

/** Date → valor de <input type="datetime-local"> no horário local. */
export function paraCampoLocal(data: Date) {
  const ajustada = new Date(data.getTime() - data.getTimezoneOffset() * 60000);
  return ajustada.toISOString().slice(0, 16);
}

export function periodoRecente(horas: number, agora = new Date()) {
  return { inicio: paraCampoLocal(new Date(agora.getTime() - horas * 3600_000)), fim: paraCampoLocal(agora) };
}

export function formatarBytes(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / 1024 / 1024).toFixed(2)} MiB`;
}

export function formatarDiferenca(segundos: number) {
  const absoluto = Math.abs(segundos);
  const sentido = segundos < 0 ? "antes" : segundos > 0 ? "depois" : "";
  const texto = absoluto < 60 ? `${absoluto.toFixed(0)} s` : `${Math.floor(absoluto / 60)} min ${Math.round(absoluto % 60)} s`;
  return sentido ? `${texto} ${sentido} da captura` : "mesmo instante";
}
