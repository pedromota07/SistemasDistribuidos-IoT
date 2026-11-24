// A análise grava caixas nos pixels ARMAZENADOS (sem aplicar a rotação EXIF). A interface desenha a
// imagem crua e aplica a mesma transformação à imagem e às caixas, para manter o alinhamento.

/** Lê a tag Orientation (0x0112) de um JPEG. Devolve 1 se ausente, PNG ou ilegível. */
export function lerOrientacaoExif(bytes: ArrayBuffer): number {
  const dados = new DataView(bytes);
  if (dados.byteLength < 4 || dados.getUint16(0) !== 0xffd8) return 1;
  let posicao = 2;
  while (posicao + 4 <= dados.byteLength) {
    const marcador = dados.getUint16(posicao);
    const tamanho = dados.getUint16(posicao + 2);
    if (marcador === 0xffe1 && posicao + 10 <= dados.byteLength && dados.getUint32(posicao + 4) === 0x45786966) {
      const inicioTiff = posicao + 10;
      if (inicioTiff + 8 > dados.byteLength) return 1;
      const pequeno = dados.getUint16(inicioTiff) === 0x4949;
      const deslocamentoIfd = dados.getUint32(inicioTiff + 4, pequeno);
      const ifd = inicioTiff + deslocamentoIfd;
      if (ifd + 2 > dados.byteLength) return 1;
      const entradas = dados.getUint16(ifd, pequeno);
      for (let indice = 0; indice < entradas; indice += 1) {
        const entrada = ifd + 2 + indice * 12;
        if (entrada + 12 > dados.byteLength) return 1;
        if (dados.getUint16(entrada, pequeno) === 0x0112) {
          const valor = dados.getUint16(entrada + 8, pequeno);
          return valor >= 1 && valor <= 8 ? valor : 1;
        }
      }
      return 1;
    }
    if ((marcador & 0xff00) !== 0xff00 || marcador === 0xffda) return 1;
    posicao += 2 + tamanho;
  }
  return 1;
}

export interface Dimensoes {
  largura: number;
  altura: number;
}

/** Dimensões exibidas após a orientação (5–8 trocam largura e altura). */
export function dimensoesOrientadas({ largura, altura }: Dimensoes, orientacao: number): Dimensoes {
  return orientacao >= 5 ? { largura: altura, altura: largura } : { largura, altura };
}

/** Converte um ponto dos pixels armazenados para o sistema exibido (orientado). */
export function orientarPonto(x: number, y: number, { largura: L, altura: A }: Dimensoes, orientacao: number) {
  switch (orientacao) {
    case 2: return { x: L - x, y };
    case 3: return { x: L - x, y: A - y };
    case 4: return { x, y: A - y };
    case 5: return { x: y, y: x };
    case 6: return { x: A - y, y: x };
    case 7: return { x: A - y, y: L - x };
    case 8: return { x: y, y: L - x };
    default: return { x, y };
  }
}

export interface CaixaPixels {
  x_min: number;
  y_min: number;
  x_max: number;
  y_max: number;
}

export function orientarCaixa(caixa: CaixaPixels, original: Dimensoes, orientacao: number): CaixaPixels {
  const a = orientarPonto(caixa.x_min, caixa.y_min, original, orientacao);
  const b = orientarPonto(caixa.x_max, caixa.y_max, original, orientacao);
  return { x_min: Math.min(a.x, b.x), y_min: Math.min(a.y, b.y), x_max: Math.max(a.x, b.x), y_max: Math.max(a.y, b.y) };
}

/** Aplica ao contexto do canvas a transformação que desenha a imagem crua já orientada. */
export function aplicarOrientacaoCanvas(contexto: CanvasRenderingContext2D, { largura: L, altura: A }: Dimensoes,
                                        orientacao: number) {
  switch (orientacao) {
    case 2: contexto.transform(-1, 0, 0, 1, L, 0); break;
    case 3: contexto.transform(-1, 0, 0, -1, L, A); break;
    case 4: contexto.transform(1, 0, 0, -1, 0, A); break;
    case 5: contexto.transform(0, 1, 1, 0, 0, 0); break;
    case 6: contexto.transform(0, 1, -1, 0, A, 0); break;
    case 7: contexto.transform(0, -1, -1, 0, A, L); break;
    case 8: contexto.transform(0, -1, 1, 0, 0, L); break;
    default: break;
  }
}
