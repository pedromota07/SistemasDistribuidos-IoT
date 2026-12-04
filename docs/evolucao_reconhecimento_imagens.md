# Reconhecimento de inscrições e evolução do detector

## OCR — versão v4.1

A versão `yoloworld-s-vasos-tesseract-v4.1` mantém o perfil e os pesos YOLO-World da v4. O OCR de cena ganha uma segunda tentativa somente se o reconhecimento original retornar sem texto. A recuperação usa margem de 20% por lado, depois normalização de iluminação. Mantém a concordância PSM 10/8 e os limiares de confiança existentes; as caixas são remapeadas à imagem original. Não altera os bytes armazenados. As versões anteriores preservam seu comportamento.

O OCR é sempre condicionado ao YOLO: só executa depois de uma detecção válida. O modo independente (`OCR_SEM_DETECCAO=1`) não é aceito: o worker e a API recusam essa configuração na partida. Para avaliar a v4.1 em ambiente de teste:

```dotenv
VERSAO_PIPELINE_ANALISE=yoloworld-s-vasos-tesseract-v4.1
OCR_SEM_DETECCAO=0
RECONCILIAR_TAREFAS_ANALISE=0
```

A recuperação de glifos vale somente para a v4.1. O perfil ativo, `yoloworld-s-categorias-r2` (copo, planta em vaso e vaso de planta), mantém o OCR original. Não reprocessar o acervo em massa. Verificar o hash dos pesos no build e usar a mesma versão de pipeline nos serviços que produzem/consomem resultados. Não alterar o InfluxDB para esta etapa.

## Resultados dos experimentos locais

- Seis capturas de webcam: OCR isolado original acertou 2/4 inscrições; a recuperação experimental acertou 4/4. Nas duas imagens sem inscrição não gerou texto. Trata-se de regressão em uma amostra pequena, não de estimativa de generalização.
- Acervo de desenvolvimento: 19 imagens distintas, 18 com inscrições. OCR exato passou de 12/18 a 14/18. CLAHE no detector especializado elevou o acerto de conjunto de classes de 14/19 a 17/19; nas seis capturas recentes não elevou 2/6. Não habilitar CLAHE como padrão do detector sem validação adicional.
- YOLOv8s especializado: 64 imagens de treino e 12 de validação; 6 épocas; melhor mAP@50 de 89,55%, recall de 77,34% e mAP@50–95 de 72,19% na validação interna. Nas seis capturas, 2/6 acertos de conjunto de classes com 416 px e limiar 0,25. A caixa da planta não abrangia adequadamente o recipiente. Peso experimental não aprovado para substituir a v4.
- Treinamento LSTM complementar com EMNIST: 1.260 amostras de treino, 420 de validação, disjuntas por índice de origem (não por escritor). BCER de 64,254% para 24,333% nessa base. Não validado em fotos de cena; manter Tesseract atual.
- Originais, credenciais, pesos experimentais, resultados por imagem e dados privados ficam fora do Git.

## Continuidade do YOLO

Priorizar imagens reais de celular e webcam dos recipientes usados no projeto. Anotar toda a extensão visível de cada objeto (vaso vazio, planta com recipiente, copo); conservar negativos reais do fundo. Separar por objeto/sessão de captura antes de aplicar augmentations; evitar duplicatas entre splits. Manter as seis capturas já examinadas como regressão, e reservar novas capturas inéditas para aceitação. Não usar as seis no treino enquanto forem referência de regressão.

Reproduzir o piloto em ambiente descartável, sem banco nem rede. Usar YOLOv8s COCO com hash verificado, dataset YOLO com classes cup, vase, potted plant; imgsz=416, batch=2, freeze=10, AdamW, lr0=0.0005, workers=0, seed=42. Na CPU do notebook, usar uma thread PyTorch e uma interop, desabilitar MKL-DNN e modo determinístico. Na combinação Ultralytics 8.3.40 / NumPy 2.4.6, a validação precisa de compatibilidade com np.trapezoid no lugar de np.trapz (apenas processo de treino). Começar com teste curto antes de ampliar épocas. Registrar métricas e hash de best.pt; não publicar pesos sem aprovação.

Critério: medir acertos de classe, localização das caixas, falsos positivos, OCR exato e tempo de processamento em novas fotos de celular e notebook. A meta de reconhecimento é superior a 90%, não um resultado já comprovado. Na avaliação offline, medir a detecção e o OCR separadamente, para localizar as falhas de cada componente. No serviço, o OCR continua condicionado à detecção.
