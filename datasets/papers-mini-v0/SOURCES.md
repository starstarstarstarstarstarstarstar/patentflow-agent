# Sources and attribution: papers-mini-v0

The text in `corpus.jsonl.gz` and the quotes in `support_items.jsonl` come from the fifteen papers
below. Each was published on arXiv by its authors under the licence shown. The licence of every
paper was read from arXiv's own metadata record (not from the PDF, not assumed) on
2026-11-26, and is read again by `benchmarks/papers/fetch_papers.py fetch`, which
refuses a paper whose licence has changed.

| arXiv id | Title | Authors | Licence |
|---|---|---|---|
| [2409.16657v2](https://arxiv.org/abs/2409.16657v2) | Post-Transition Metal Sn-Based Chalcogenide Perovskites: A Promising Lead-Free and Transition Metal Alternative for Stable, High-Performance Photovoltaics | Surajit Adhikari, Sankhasuvra Das, and Priya Johari | [CC BY 4.0](http://creativecommons.org/licenses/by/4.0/) |
| [2410.22097v1](https://arxiv.org/abs/2410.22097v1) | Generalized arcsine laws for a sluggish random walker with subdiffusive growth | Giuseppe Del Vecchio Del Vecchio, Satya N. Majumdar | [CC BY 4.0](http://creativecommons.org/licenses/by/4.0/) |
| [2503.01022v1](https://arxiv.org/abs/2503.01022v1) | LLM-Fusion: A Novel Multimodal Fusion Model for Accelerated Material Discovery | Onur Boyar, Indra Priyadarsini, Seiji Takeda, Lisa Hamada | [CC BY 4.0](http://creativecommons.org/licenses/by/4.0/) |
| [2503.00016v1](https://arxiv.org/abs/2503.00016v1) | Time-Irreversible Quantum-Classical Dynamics of Molecular Models in the Brain | Alessandro Sergi, Antonino Messina, Rosalba Saija, Gabriella Martino, Maria Teresa Caccamo, Min-Fang Kuo, and Michael A. Nitsche | [CC BY 4.0](http://creativecommons.org/licenses/by/4.0/) |
| [2503.00473v1](https://arxiv.org/abs/2503.00473v1) | Condensation energy of superconducting BEC of non-interacting Cooper pairs in multilayers | I. Ch\'avez, P. Salas, J.J. Valencia and M.A. Sol\'is | [CC BY 4.0](http://creativecommons.org/licenses/by/4.0/) |
| [2503.00498v1](https://arxiv.org/abs/2503.00498v1) | Theoretical and Experimental Investigations of High-Performance Sr2CoNbO6-delta Double Perovskite for IT-SOFC Cathode Applications | Jyotsana Kalaa, Vicky Dhongde, Suddhasatwa Basu, Brajesh Kumar Mani and M. Ali Haider | [CC BY 4.0](http://creativecommons.org/licenses/by/4.0/) |
| [2503.00028v1](https://arxiv.org/abs/2503.00028v1) | Genetics-Driven Personalized Disease Progression Model | Haoyu Yang, Sanjoy Dey, Pablo Meyer | [CC BY 4.0](http://creativecommons.org/licenses/by/4.0/) |
| [2503.00049v1](https://arxiv.org/abs/2503.00049v1) | Omni-SILA: Towards Omni-scene Driven Visual Sentiment Identifying, Locating and Attributing in Videos | Jiamin Luo, Jingjing Wang, Junxiao Ma, Yujie Jin, Shoushan Li, Guodong Zhou | [CC BY 4.0](http://creativecommons.org/licenses/by/4.0/) |
| [2503.00052v1](https://arxiv.org/abs/2503.00052v1) | RURA-Net: A general disease diagnosis method based on Zero-Shot Learning | Yan Su, Qiulin Wu, Weizhen Li, Chengchang Pan, Honggang Qi | [CC BY 4.0](http://creativecommons.org/licenses/by/4.0/) |
| [2503.00197v1](https://arxiv.org/abs/2503.00197v1) | Unveiling sex dimorphism in the healthy cardiac anatomy: fundamental differences between male and female heart shapes | Beatrice Moscoloni, Cameron Beeche, Julio A. Chirinos, Patrick Segers, Mathias Peirlinck | [CC BY 4.0](http://creativecommons.org/licenses/by/4.0/) |
| [2503.00776v1](https://arxiv.org/abs/2503.00776v1) | Validity of the total quasi-steady-state approximation in stochastic biochemical reaction networks | Yun Min Song, Kangmin Lee, and Jae Kyoung Kim | [CC BY 4.0](http://creativecommons.org/licenses/by/4.0/) |
| [2503.01226v1](https://arxiv.org/abs/2503.01226v1) | Dementia Insights: A Context-Based MultiModal Approach | Sahar Sinene Mehdoui, Abdelhamid Bouzid, Daniel Sierra-Sosa and Adel Elmaghraby | [CC BY 4.0](http://creativecommons.org/licenses/by/4.0/) |
| [2503.00006v1](https://arxiv.org/abs/2503.00006v1) | Classification of states on certain orthomodular structures | Lavinia Corina Ciungu | [CC0 1.0](http://creativecommons.org/publicdomain/zero/1.0/) |
| [2503.00010v1](https://arxiv.org/abs/2503.00010v1) | Wakamatsu-tilting subcategories in extriangulated categories | Zhiwei Zhu, Jiaqun Wei | [CC BY 4.0](http://creativecommons.org/licenses/by/4.0/) |
| [2503.00017v1](https://arxiv.org/abs/2503.00017v1) | Rozenfeld's Geometric Approach to Spinors | V.V. Varlamov | [CC0 1.0](http://creativecommons.org/publicdomain/zero/1.0/) |

## What was changed (CC BY 4.0 asks that changes are said)

- The text was taken out of each PDF by a program (`prooflayer.ingest.PdfParser`) and cut into
  passages by another (`prooflayer.chunk.StructureChunker`). Nothing was corrected by hand.
  Formulas, tables, footnotes and page headers come out damaged or in the wrong place
  (`docs/prooflayer/INGEST-LIMITS.md`). **Any error in the text here was made by these programs,
  not by the authors.** To quote a paper, read the paper.
- Figures are not included. The PDFs are not included.
- Half of the statements in `support_items.jsonl` were changed ON PURPOSE so that they say something
  the paper does not say (a different number, unit or name, an added or removed "not", an added
  condition). They are test items. `construction.jsonl` says which ones and what was changed.
  **A statement in `support_items.jsonl` must never be read as a claim made by the authors.**

The authors did not take part in this dataset and do not endorse it.

## The two CC0 papers

2503.00006 and 2503.00017 are in the public domain (CC0 1.0). They are named here all the same.

## How the papers were chosen

By a rule that is code (`benchmarks/papers/fetch_papers.py`, function `keep`), not by reading
them: three papers kept from build step 09, then the first three papers by arXiv id in each of
four subject sets (physics:cond-mat, cs, q-bio, math) among the records arXiv stamped on
2025-03-04 that have an allowed licence, an id starting with 2503., one
version only, and a source of at most 3000 kB. Licences that are NOT allowed
here: CC BY-SA, CC BY-NC-SA, CC BY-NC-ND, and arXiv's own non-exclusive licence to distribute
(the most common one), because they do not clearly allow the text to be copied into a repository
under this project's terms.
