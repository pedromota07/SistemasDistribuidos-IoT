"""YOLOv8 pré-treinado no COCO, somente CPU, com pesos fixados por SHA-256.

O Ultralytics só é importado ao carregar o modelo, para que testes unitários e a
validação de configuração rodem sem PyTorch.
"""
from dataclasses import dataclass
import hashlib
import math

from analise_imagens.falhas import FalhaPermanente, FalhaTransitoria


@dataclass(frozen=True)
class Deteccao:
    classe: str
    confianca: float
    x_min: float
    y_min: float
    x_max: float
    y_max: float


def sha256_arquivo(caminho):
    resumo = hashlib.sha256()
    with open(caminho, "rb") as arquivo:
        for bloco in iter(lambda: arquivo.read(1 << 20), b""):
            resumo.update(bloco)
    return resumo.hexdigest()


def converter_caixas(nomes, caixas, confiancas, classes, largura, altura, limiar, classes_interesse, maximo=300,
                     limiares_classe=()):
    """Converte a saída bruta (xyxy em pixels, confiança, índice de classe) em detecções válidas.

    - mantém só classes de interesse e confiança ≥ limiar (ou o mínimo próprio da classe, se maior);
    - recorta a caixa aos limites da imagem e descarta caixa degenerada ou não finita;
    - ordena por confiança decrescente (índice estável para o banco).
    """
    minimos = dict(limiares_classe)
    deteccoes = []
    for (x1, y1, x2, y2), confianca, indice_classe in zip(caixas, confiancas, classes):
        classe = nomes.get(int(indice_classe)) if isinstance(nomes, dict) else nomes[int(indice_classe)]
        valores = (float(x1), float(y1), float(x2), float(y2), float(confianca))
        if classe not in classes_interesse or not all(math.isfinite(v) for v in valores):
            continue
        if not max(limiar, minimos.get(classe, limiar)) <= valores[4] <= 1:
            continue
        x_min, y_min = max(0.0, min(valores[0], valores[2])), max(0.0, min(valores[1], valores[3]))
        x_max, y_max = min(float(largura), max(valores[0], valores[2])), min(float(altura), max(valores[1], valores[3]))
        if x_max - x_min < 1 or y_max - y_min < 1:
            continue
        deteccoes.append(Deteccao(classe, round(valores[4], 4), round(x_min, 1), round(y_min, 1),
                                  round(x_max, 1), round(y_max, 1)))
    deteccoes.sort(key=lambda d: (-d.confianca, d.classe, d.x_min, d.y_min))
    return deteccoes[:maximo]


class DetectorYolo:
    def __init__(self, configuracao, fabrica_modelo=None):
        self.configuracao = configuracao
        self.fabrica_modelo = fabrica_modelo
        self.modelo = None

    def carregar(self):
        configuracao = self.configuracao
        try:
            resumo = sha256_arquivo(configuracao.caminho_modelo)
        except OSError:
            raise FalhaPermanente("modelo_ausente") from None
        if resumo != configuracao.sha256_modelo:
            raise FalhaPermanente("modelo_divergente")
        if self.fabrica_modelo is None:
            import torch
            from ultralytics import YOLO
            torch.set_num_threads(configuracao.threads_inferencia)
            self.fabrica_modelo = YOLO
        self.modelo = self.fabrica_modelo(str(configuracao.caminho_modelo))
        nomes = set(self.modelo.names.values() if isinstance(self.modelo.names, dict) else self.modelo.names)
        if set(configuracao.classes_interesse) - nomes:
            raise FalhaPermanente("classes_indisponiveis_no_modelo")
        return self

    def detectar(self, imagem):
        """`imagem` é PIL RGB; coordenadas em pixels da imagem armazenada."""
        if self.modelo is None:
            self.carregar()
        configuracao = self.configuracao
        try:
            # NMS agnóstico (perfis de categorias): suprime caixas equivalentes dos sinônimos; as classes
            # de distração também participam, e uma tigela bem reconhecida pode vencer um copo.
            opcoes = {"agnostic_nms": True} if configuracao.nms_agnostico else {}
            resultado = self.modelo.predict(source=imagem, imgsz=configuracao.tamanho_inferencia,
                                            conf=configuracao.limiar_confianca, device="cpu",
                                            verbose=False, max_det=300, **opcoes)[0]
            caixas = resultado.boxes
            xyxy = caixas.xyxy.tolist() if caixas is not None else []
            confiancas = caixas.conf.tolist() if caixas is not None else []
            classes = caixas.cls.tolist() if caixas is not None else []
        except MemoryError:
            raise FalhaTransitoria("memoria_insuficiente") from None
        except Exception:
            raise FalhaTransitoria("falha_inferencia") from None
        return converter_caixas(self.modelo.names, xyxy, confiancas, classes, imagem.width, imagem.height,
                                configuracao.limiar_confianca, configuracao.classes_interesse,
                                limiares_classe=configuracao.limiares_classe)
