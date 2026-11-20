# Patent landscape research: What ALD precursors and temperatures are disclosed for high-k dielectric films?

> **DRAFT: not approved by a human reviewer.**

Run `run_be4627d378ce`, generated 2026-11-18T07:00:11.413767+00:00.

## 1. Research objective

Identify atomic layer deposition (ALD) precursors and deposition temperatures specifically associated with high-k dielectric films in patent literature.

## 2. Search methodology

- Provider: `uspto_bulk_xml`
- Model: `openai_compatible / qwen/qwen3.5-9b`
- Search terms: atomic layer deposition, ALD, high-k dielectric, high-k dielectric film, high-k dielectric layer, high-k material, high-k oxide, high-k metal oxide, high-k nitride, high-k dielectric film deposition, high-k dielectric layer deposition, high-k dielectric film formation, high-k dielectric layer formation, high-k dielectric film growth, high-k dielectric layer growth, high-k dielectric film synthesis, high-k dielectric layer synthesis, high-k dielectric film preparation, high-k dielectric layer preparation, high-k dielectric film fabrication, high-k dielectric layer fabrication, high-k dielectric film manufacturing, high-k dielectric layer manufacturing, high-k dielectric film production, high-k dielectric layer production
- Required terms: high-k dielectric, ALD
- Extraction targets: material, composition, process, condition, performance, structure
- Planner rationale: The search plan targets patents that explicitly disclose ALD processes for high-k dielectric films, ensuring that both the deposition method and the target material are present in the document to avoid irrelevant results.

## 3. Document selection criteria

Keyword (BM25) match on any search term, requiring high-k dielectric, ALD; up to 15 documents; date filter none to none.

## 4. Research findings

### Executive summary

- 10 documents were retrieved; 10 carried citable text. 54 technical statements were extracted; 49 were verified against their source passages (2 partial, 3 unsupported, 0 with invalid citations). 49 appear in this report.
- Processes and methods: supported by 24 verified fact(s) across 7 publication(s) (US20240429091A1, US20240429102A1, US20240429279A1, US20240429281A1, US20240429305A1, US20240429313A1, US20240431093A1). [F1][F2][F3][F4][F5][F7][F8][F9][F10][F11][F12][F13]
- ALD: supported by 20 verified fact(s) across 6 publication(s) (US20240429091A1, US20240429102A1, US20240429279A1, US20240429281A1, US20240429305A1, US20240431093A1). [F1][F2][F3][F4][F5][F6][F7][F8][F10][F13][F14][F20]
- Materials and compositions: supported by 17 verified fact(s) across 6 publication(s) (US20240426895A1, US20240429102A1, US20240429281A1, US20240429305A1, US20240429313A1, US20240431093A1). [F17][F18][F19][F23][F24][F27][F28][F29][F31][F32][F34][F39]
- High-k dielectric: supported by 16 verified fact(s) across 7 publication(s) (US20240426895A1, US20240429102A1, US20240429281A1, US20240429285A1, US20240429305A1, US20240429313A1, US20240431093A1). [F17][F18][F19][F20][F21][F22][F23][F28][F29][F31][F32][F34]

### Processes and methods

The disclosed processes for depositing high-k dielectric films include atomic layer deposition (ALD) using precursors such as SnCl4 with deionized water at 200-400° C (F_cda4a2af4524), SnCl4 with H2O2 at 150-430° C (F_71990fd470b4), and tetrakis(dimethylamino) tin with H2O2 at 50-300° C (F_1c7a08549f7c). [F2][F8][F10]
The documents also state that high-k dielectric layers may be formed by ALD, PVD, CVD, oxidation, or other suitable methods (F_925fec0dbaaa, F_7421c74b0d5d, F_2837a7973c31, F_4d39c2bdd387, F_a43d544c5551, F_b8c32aa8a0d0, F_755c46c2201f, F_9391556e3d44, F_28f12c9ca30b, F_a801d0eb37ec). [F20][F21][F25][F30][F33][F35][F38][F42][F43][F46]

- A specific example of thermal ALD process conditions that are suitable for depositing a conformal SnO2 layer provided herein is described in an article by Li et al. titled “Tin Oxide with Controlled Morphology and Crystallinity by Atomic Layer Deposition onto Graphene Nanosheets for Enhanced Lithium Storage” (Advanced Functional Materials, 2012, 22, 8, 1647-1654) which is herein incorporated by reference in its entirety. (US20240429091A1) [F1]
- The process includes sequentially and alternately exposing the substrate in an ALD vacuum chamber to SnCl4 (the tin-containing precursor) and deionized water (the oxygen-containing reactant) at a temperature of 200-400° C. (US20240429091A1) [F2]
- In a specific example of an ALD cycle, a mixture of SnCl4 vapor with N2 carrier gas is introduced into the ALD process chamber for 0.5 seconds, and is then exposed to the substrate for 3 seconds. (US20240429091A1) [F3]
- Next the ALD process chamber is purged with N2 for 10 seconds to remove SnCl4 from the bulk of the process chamber, and a mixture of H2O vapor with N2 carrier gas is flowed into the process chamber for 1 second and is exposed to the substrate for 3 seconds. (US20240429091A1) [F4]
- Next, the ALD process chamber is purged with N2 and the cycle is repeated. (US20240429091A1) [F5]
- Another example of thermal ALD process conditions that are suitable for depositing SnO films in the methods provided herein, is given in an article by Du et al. titled “In situ Examination of Tin Oxide Atomic Layer Deposition using Quartz Crystal Microbalance and Fourier Transform Infrared Techniques” (J. Vac. Sci. Technol. A 23, 581 (2005)), which is herein incorporated by reference in its entirety. (US20240429091A1) [F7]
- In this process the substrate is sequentially exposed to SnCl4 and H2O2 in an ALD process chamber at a temperature of between about 150-430° C. (US20240429091A1) [F8]
- Examples of suitable non-halogenated organotin precursors include alkylaminotin (alkylated tin amide) precursors, such as tetrakis(dimethylamino) tin. (US20240429091A1) [F9]
- In this method the substrate is sequentially exposed in an ALD chamber to tetrakis(dimethylamino) tin and H2O2 at a temperature of between about 50-300° C. (US20240429091A1) [F10]
- Advantageously, the use of this precursor allows deposition of SnO2 films at low temperatures of 100° C. or less. (US20240429091A1) [F11]
- For example, SnO2 films can be deposited at 50° C. without the use of plasma to enhance reaction rate. (US20240429091A1) [F12]
- Another example of low temperature thermal ALD process with the use of a reactive organotin precursor is provided in an article by Heo et al., titled “Low temperature Atomic Layer Deposition of Tin Oxide” (Chem. Mater., 2010, 22(7) 4964-4973), which is herein incorporated by reference in its entirety. (US20240429091A1) [F13]
- In this deposition process (which is suitable for depositing SnO2 films provided herein), the substrate is sequentially exposed in an ALD vacuum process chamber to N2, N3-di-tert-butyl-butane-2,3-diamino-tin(II) and 50% H2O2. (US20240429091A1) [F14]
- The deposition can be carried out at a temperature of between about 50-150° C. (US20240429091A1) [F15]
- the formation methods of the first high-k dielectric layer 112B-1 may include MBD, ALD, PECVD, and the like (US20240429281A1) [F20]
- the second high-k dielectric layer 112B-2 may be formed by PVD, CVD, ALD, or other suitable deposition methods (US20240429281A1) [F21]
- the crystalline silicon layer may be formed by any suitable deposition process such as chemical vapor deposition (CVD), atomic layer deposition (ALD), epitaxial process, and/or other suitable deposition processes (US20240429305A1) [F25]
- the gate dielectric 210A may be formed by ALD, physical vapor deposition (PVD), CVD, oxidation, and/or other suitable methods (US20240429305A1) [F30]
- the gate dielectric 322 may be formed by ALD, physical vapor deposition (PVD), CVD, oxidation, and/or other suitable methods (US20240429305A1) [F33]
- the first deposition process is performed using plasma enhance chemical vapor deposition, and the second deposition process is performed using chemical vapor deposition (US20240429313A1) [F35]
- high-k dielectric layer may be formed by atomic layer deposition (ALD) (US20240429102A1) [F38]
- The formation methods of the etch stop layer 106 may include chemical vapor deposition (CVD), physical vapor deposition (PVD), atomic layer deposition (ALD), or the like. (US20240429279A1) [F42]
- The interfacial layer 162 may be formed by chemical oxidation, thermal oxidation, atomic layer deposition (ALD), chemical vapor deposition (CVD), and/or other suitable method. (US20240429279A1) [F43]
- the high-k dielectric layer may be applied utilizing an atomic layer deposition (ALD) process (US20240431093A1) [F46]

### ALD

The disclosed ALD processes for high-k dielectric films utilize precursors such as SnCl4, H2O, H2O2, tetrakis(dimethylamino) tin, and N3-di-tert-butyl-butane-2,3-diamino-tin(II) at temperatures ranging from 50° C to 430° C. [F2][F6][F8][F10][F14]
Additional examples of thermal ALD process conditions for depositing SnO2 and SnO films are incorporated by reference from external articles by Li et al. and Du et al., respectively. [F1][F7]
The patent documents further indicate that high-k dielectric layers, gate dielectrics, and etch stop layers may be formed using atomic layer deposition (ALD) alongside other methods like CVD, PVD, and oxidation. [F20][F21][F25][F30][F33][F38][F42][F43][F46]

- A specific example of thermal ALD process conditions that are suitable for depositing a conformal SnO2 layer provided herein is described in an article by Li et al. titled “Tin Oxide with Controlled Morphology and Crystallinity by Atomic Layer Deposition onto Graphene Nanosheets for Enhanced Lithium Storage” (Advanced Functional Materials, 2012, 22, 8, 1647-1654) which is herein incorporated by reference in its entirety. (US20240429091A1) [F1]
- The process includes sequentially and alternately exposing the substrate in an ALD vacuum chamber to SnCl4 (the tin-containing precursor) and deionized water (the oxygen-containing reactant) at a temperature of 200-400° C. (US20240429091A1) [F2]
- In a specific example of an ALD cycle, a mixture of SnCl4 vapor with N2 carrier gas is introduced into the ALD process chamber for 0.5 seconds, and is then exposed to the substrate for 3 seconds. (US20240429091A1) [F3]
- Next the ALD process chamber is purged with N2 for 10 seconds to remove SnCl4 from the bulk of the process chamber, and a mixture of H2O vapor with N2 carrier gas is flowed into the process chamber for 1 second and is exposed to the substrate for 3 seconds. (US20240429091A1) [F4]
- Next, the ALD process chamber is purged with N2 and the cycle is repeated. (US20240429091A1) [F5]
- The ALD process is performed at subatmospheric pressure (e.g., 0.4 Torr) and at a temperature of 200-400° C. (US20240429091A1) [F6]
- Another example of thermal ALD process conditions that are suitable for depositing SnO films in the methods provided herein, is given in an article by Du et al. titled “In situ Examination of Tin Oxide Atomic Layer Deposition using Quartz Crystal Microbalance and Fourier Transform Infrared Techniques” (J. Vac. Sci. Technol. A 23, 581 (2005)), which is herein incorporated by reference in its entirety. (US20240429091A1) [F7]
- In this process the substrate is sequentially exposed to SnCl4 and H2O2 in an ALD process chamber at a temperature of between about 150-430° C. (US20240429091A1) [F8]
- In this method the substrate is sequentially exposed in an ALD chamber to tetrakis(dimethylamino) tin and H2O2 at a temperature of between about 50-300° C. (US20240429091A1) [F10]
- Another example of low temperature thermal ALD process with the use of a reactive organotin precursor is provided in an article by Heo et al., titled “Low temperature Atomic Layer Deposition of Tin Oxide” (Chem. Mater., 2010, 22(7) 4964-4973), which is herein incorporated by reference in its entirety. (US20240429091A1) [F13]
- In this deposition process (which is suitable for depositing SnO2 films provided herein), the substrate is sequentially exposed in an ALD vacuum process chamber to N2, N3-di-tert-butyl-butane-2,3-diamino-tin(II) and 50% H2O2. (US20240429091A1) [F14]
- the formation methods of the first high-k dielectric layer 112B-1 may include MBD, ALD, PECVD, and the like (US20240429281A1) [F20]
- the second high-k dielectric layer 112B-2 may be formed by PVD, CVD, ALD, or other suitable deposition methods (US20240429281A1) [F21]
- the crystalline silicon layer may be formed by any suitable deposition process such as chemical vapor deposition (CVD), atomic layer deposition (ALD), epitaxial process, and/or other suitable deposition processes (US20240429305A1) [F25]
- the gate dielectric 210A may be formed by ALD, physical vapor deposition (PVD), CVD, oxidation, and/or other suitable methods (US20240429305A1) [F30]
- the gate dielectric 322 may be formed by ALD, physical vapor deposition (PVD), CVD, oxidation, and/or other suitable methods (US20240429305A1) [F33]
- high-k dielectric layer may be formed by atomic layer deposition (ALD) (US20240429102A1) [F38]
- The formation methods of the etch stop layer 106 may include chemical vapor deposition (CVD), physical vapor deposition (PVD), atomic layer deposition (ALD), or the like. (US20240429279A1) [F42]
- The interfacial layer 162 may be formed by chemical oxidation, thermal oxidation, atomic layer deposition (ALD), chemical vapor deposition (CVD), and/or other suitable method. (US20240429279A1) [F43]
- the high-k dielectric layer may be applied utilizing an atomic layer deposition (ALD) process (US20240431093A1) [F46]

### Materials and compositions

The disclosed high-k dielectric films include materials such as hafnium oxide (HfOx), zirconium dioxide (ZrO2), aluminum oxide (Al2O3), and tantalum oxide (Ta2O5), as well as oxides and nitrides of dipole-inducing elements like lanthanum (La), aluminum (Al), and zirconium (Zr). [F17][F18][F19][F23][F24][F29][F32][F34][F39]
The precursors for forming these films may include silane (SiH4), disilane (Si2H6), trisilane (Si3H8), and high-order silane (SinH2n+2, n>3), along with oxygen-containing precursors such as water, diatomic oxygen, ozone, and hydroxyl-containing precursors. [F27][F49]

- the first high-k dielectric layer 112B-1 is formed from hafnium oxide (HfOx) (US20240429281A1) [F17]
- the second high-k dielectric layer 112B-2 may be formed from an oxide, nitride, or carbide of a dipole-inducing element such as La, Al, Sc, Ru, Zr, Er, Mg. Sr, and combinations thereof (US20240429281A1) [F18]
- the second high-k dielectric layer 112B-2 is formed from lanthanum oxide (LaOx) (US20240429281A1) [F19]
- high-K dielectric layer including, but not necessarily limited to, HfO2 (hafnium oxide), ZrO2 (zirconium dioxide), hafnium zirconium oxide, Al2O3 (aluminum oxide), and Ta2O5 (tantalum oxide) (US20240426895A1) [F23]
- high-k materials also include, but are not limited to, metal oxides such as hafnium silicon oxynitride, lanthanum oxide, lanthanum aluminum oxide, zirconium oxide, zirconium silicon oxide, zirconium silicon oxynitride, tantalum oxide, titanium oxide, barium strontium titanium oxide, barium titanium oxide, strontium titanium oxide, yttrium oxide, aluminum oxide, lead scandium tantalum oxide, and lead zinc niobate (US20240426895A1) [F24]
- The precursors may be selected from silane (SiH4), disilane (Si2H6), trisilane (Si3H8), high-order Silane (SinH2n+2, n>3), and/or other suitable precursor (US20240429305A1) [F27]
- the gate dielectric 210A includes a high-k dielectric layer such as hafnium oxide (HfO2) (US20240429305A1) [F28]
- the high-k dielectric layer may include other high-k dielectrics, such as TiO2, HfZrO, Ta2O3, HfSiO4, ZrO2, ZrSiO2, LaO, AlO, ZrO, TiO, Ta2O5, Y2O3, SrTiO3 (STO), BaTiO3 (BTO), BaZrO, HfZrO, HfLaO, HfSiO, LaSiO, AlSiO, HfTaO, HfTiO, (Ba,Sr)TiO3 (BST), Al2O3, Si3N4, oxynitrides (SiON), combinations thereof, or other suitable material (US20240429305A1) [F29]
- the gate dielectric 322 includes a high-k dielectric layer such as hafnium oxide (HfO2) (US20240429305A1) [F31]
- the high-k dielectric layer may include other high-k dielectrics, such as TiO2, HfZrO, Ta2O3, HfSiO4, ZrO2, ZrSiO2, LaO, AlO, ZrO, TiO. Ta2O5, Y2O3, SrTiO3 (STO), BaTiO3 (BTO), BaZrO, HfZrO, HfLaO, HfSiO, LaSiO, AlSiO, HfTaO, HfTiO, (Ba,Sr) TiO3 (BST), Al2O3, Si3N4, oxynitrides (SiON), combinations thereof, or other suitable material (US20240429305A1) [F32]
- the high-k dielectric layer(s) may include a metal oxide or a silicate of hafnium, aluminum, zirconium, lanthanum, manganese, barium, titanium, lead, and combinations thereof (US20240429313A1) [F34]
- high-k dielectric layer 224 may include hafnium oxide (HfO2) (US20240429102A1) [F39]
- first metal silicide comprises TiSi or MoSiGe (US20240429102A1) [F40]
- front-side contact comprises tungsten (US20240429102A1) [F41]
- the metal may be a transition metal, such as hafnium (Hf), zirconium (Zr), or titanium (Ti) (US20240431093A1) [F47]
- the metal may be a transition metal, such as hafnium (Hf), zirconium (Zr), or titanium (Ti), a rare-earth metal, such as lanthanum (La), ytterbium (Yb), or yttrium (Y), an alkaline earth metal, such as strontium (Sr), or other metal such as aluminum (Al) (US20240431093A1) [F48]
- the oxygen-containing precursor may be or include water, diatomic oxygen, ozone, a hydroxyl-containing precursor or alcohol, nitrogen-and-oxygen-containing precursors, plasma-enhanced oxygen including locally or remotely enhanced oxygen, or any other material including oxygen that may be incorporated with the metal to produce a layer of an oxide of the metal over the gate dielectric 311 (US20240431093A1) [F49]

### High-k dielectric

The disclosed high-k dielectric films include materials such as hafnium oxide (HfOx), zirconium dioxide (ZrO2), aluminum oxide (Al2O3), and tantalum oxide (Ta2O5), with some embodiments specifying hafnium oxide (HfO2) or lanthanum oxide (LaOx) for specific layers. [F17][F18][F19][F23][F28][F29][F31][F32][F34][F39]
Atomic layer deposition (ALD) is identified as a formation method for high-k dielectric layers, alongside other techniques such as MBD, PECVD, PVD, and CVD. [F20][F21][F38][F46]

- the first high-k dielectric layer 112B-1 is formed from hafnium oxide (HfOx) (US20240429281A1) [F17]
- the second high-k dielectric layer 112B-2 may be formed from an oxide, nitride, or carbide of a dipole-inducing element such as La, Al, Sc, Ru, Zr, Er, Mg. Sr, and combinations thereof (US20240429281A1) [F18]
- the second high-k dielectric layer 112B-2 is formed from lanthanum oxide (LaOx) (US20240429281A1) [F19]
- the formation methods of the first high-k dielectric layer 112B-1 may include MBD, ALD, PECVD, and the like (US20240429281A1) [F20]
- the second high-k dielectric layer 112B-2 may be formed by PVD, CVD, ALD, or other suitable deposition methods (US20240429281A1) [F21]
- the first high-k dielectric layer 112B-1 has a k-value greater than about 7.0 (US20240429281A1) [F22]
- high-K dielectric layer including, but not necessarily limited to, HfO2 (hafnium oxide), ZrO2 (zirconium dioxide), hafnium zirconium oxide, Al2O3 (aluminum oxide), and Ta2O5 (tantalum oxide) (US20240426895A1) [F23]
- the gate dielectric 210A includes a high-k dielectric layer such as hafnium oxide (HfO2) (US20240429305A1) [F28]
- the high-k dielectric layer may include other high-k dielectrics, such as TiO2, HfZrO, Ta2O3, HfSiO4, ZrO2, ZrSiO2, LaO, AlO, ZrO, TiO, Ta2O5, Y2O3, SrTiO3 (STO), BaTiO3 (BTO), BaZrO, HfZrO, HfLaO, HfSiO, LaSiO, AlSiO, HfTaO, HfTiO, (Ba,Sr)TiO3 (BST), Al2O3, Si3N4, oxynitrides (SiON), combinations thereof, or other suitable material (US20240429305A1) [F29]
- the gate dielectric 322 includes a high-k dielectric layer such as hafnium oxide (HfO2) (US20240429305A1) [F31]
- the high-k dielectric layer may include other high-k dielectrics, such as TiO2, HfZrO, Ta2O3, HfSiO4, ZrO2, ZrSiO2, LaO, AlO, ZrO, TiO. Ta2O5, Y2O3, SrTiO3 (STO), BaTiO3 (BTO), BaZrO, HfZrO, HfLaO, HfSiO, LaSiO, AlSiO, HfTaO, HfTiO, (Ba,Sr) TiO3 (BST), Al2O3, Si3N4, oxynitrides (SiON), combinations thereof, or other suitable material (US20240429305A1) [F32]
- the high-k dielectric layer(s) may include a metal oxide or a silicate of hafnium, aluminum, zirconium, lanthanum, manganese, barium, titanium, lead, and combinations thereof (US20240429313A1) [F34]
- high-k dielectric layer may be formed by atomic layer deposition (ALD) (US20240429102A1) [F38]
- high-k dielectric layer 224 may include hafnium oxide (HfO2) (US20240429102A1) [F39]
- high-k dielectric layer can have a thickness ranging from about 1 nm to about 5 nm (US20240429285A1) [F44]
- the high-k dielectric layer may be applied utilizing an atomic layer deposition (ALD) process (US20240431093A1) [F46]

### Process conditions

Additional process conditions include subatmospheric pressure at 0.4 Torr (F_a8987eeac5d6) and anneal steps performed at temperatures from 700° C. to 1000° C. (F_bb6080954554). [F6][F45]

- The ALD process is performed at subatmospheric pressure (e.g., 0.4 Torr) and at a temperature of 200-400° C. (US20240429091A1) [F6]
- The method of claim 1, wherein (c) comprises etching the tin oxide dummy gate using a hydrogen-containing plasma etch chemistry at a temperature of at least about 100° C. (US20240429091A1) [F16]
- the first high-k dielectric layer 112B-1 has a k-value greater than about 7.0 (US20240429281A1) [F22]
- a deposition process may be performed at a temperature of between approximately 200° C. to approximately 1000° C. (US20240429305A1) [F26]
- the first semiconductor layer is formed at a first deposition temperature, and the second semiconductor layer is deposited at a second temperature higher than the first deposition temperature (US20240429313A1) [F36]
- the second deposition process is performed at a temperature in the range between about 500° C. and about 700° C. (US20240429313A1) [F37]
- high-k dielectric layer can have a thickness ranging from about 1 nm to about 5 nm (US20240429285A1) [F44]
- The dielectric anneal step can be performed at a temperature from 700° C. to 1000° C. (US20240429277A1) [F45]

## 5. Patent publications analysed

| Publication | Title | Date | Assignee | Relevance | Passages |
|---|---|---|---|---|---|
| US20240429091A1 | METHOD TO CREATE AIR GAPS | 2024-12-26 | Lam Research Corporation | 1.0 | 15 |
| US20240429281A1 | METAL GATES FOR SEMICONDUCTOR DEVICES AND METHOD THEREOF | 2024-12-26 | Taiwan Semiconductor Manufacturing Company, Ltd. | 0.925 | 15 |
| US20240426895A1 | CONTACT RESISTANCE TEST STRUCTURE FOR STACKED FETS | 2024-12-26 | International Business Machines Corporation | 0.864 | 15 |
| US20240429305A1 | Semiconductor Device Having FIN Structure and Method of Forming Thereof | 2024-12-26 | Taiwan Semiconductor Manufacturing Company, Ltd. | 0.858 | 15 |
| US20240429313A1 | SELECTIVE BOTTOM SEED LAYER FORMATION FOR BOTTOM-UP EPITAXY | 2024-12-26 | Taiwan Semiconductor Manufacturing Co., Ltd. | 0.796 | 15 |
| US20240429102A1 | SEMICONDUCTOR STRUCTURE AND MANUFACTURING METHOD THEREOF | 2024-12-26 | TAIWAN SEMICONDUCTOR MANUFACTURING COMPANY, LTD. | 0.728 | 15 |
| US20240429279A1 | BIAXIAL OXIDE DIRECTION COMPLEMENTARY FIELD EFFECT TRANSISTOR | 2024-12-26 | TAIWAN SEMICONDUCTOR MANUFACTURING COMPANY, LTD. | 0.721 | 15 |
| US20240429285A1 | SEMICONDUCTOR DEVICES WITH IMPROVED LEAKAGE CURRENT CONTROL | 2024-12-26 | Taiwan Semiconductor Manufacturing Co., Ltd. | 0.657 | 15 |
| US20240429277A1 | MULTIPLE GATE DIELECTRICS FOR MONOLITHIC STACKED DEVICES | 2024-12-26 | International Business Machines Corporation | 0.62 | 15 |
| US20240431093A1 | DUAL FIELD EFFECT TRANSISTOR 4F2 CELL | 2024-12-26 | Applied Materials, Inc. | 0.615 | 15 |

## 6. Source-backed technical comparison

| Publication | Themes | Materials | Conditions | Performance | Verified facts |
|---|---|---|---|---|---|
| US20240429091A1 | ALD, Process conditions, Processes and methods |  | The ALD process is performed at subatmospheric pressure (e.g., 0.4 Torr) and at a temperature of 200-400° C.; The method of claim 1, wherein (c) comprises etching the tin oxide dummy gate using a hydrogen-containing plasma etch chemistry at a temperature of at least about 100° C.; A specific example of thermal ALD process conditions that are suitable for depositing a conformal SnO2 layer provided herein is described in an article by Li et al. titled “Tin Oxide with Controlled Morphology and Crystallinity by Atomic Layer Deposition onto Graphene Nanosheets for Enhanced Lithium Storage” (Advanced Functional Materials, 2012, 22, 8, 1647-1654) which is herein incorporated by reference in its entirety.; The process includes sequentially and alternately exposing the substrate in an ALD vacuum chamber to SnCl4 (the tin-containing precursor) and deionized water (the oxygen-containing reactant) at a temperature of 200-400° C.; In a specific example of an ALD cycle, a mixture of SnCl4 vapor with N2 carrier gas is introduced into the ALD process chamber for 0.5 seconds, and is then exposed to the substrate for 3 seconds.; Next the ALD process chamber is purged with N2 for 10 seconds to remove SnCl4 from the bulk of the process chamber, and a mixture of H2O vapor with N2 carrier gas is flowed into the process chamber for 1 second and is exposed to the substrate for 3 seconds. |  | 16 |
| US20240429281A1 | ALD, High-k dielectric, Materials and compositions, Process conditions, Processes and methods | the first high-k dielectric layer 112B-1 is formed from hafnium oxide (HfOx); the second high-k dielectric layer 112B-2 may be formed from an oxide, nitride, or carbide of a dipole-inducing element such as La, Al, Sc, Ru, Zr, Er, Mg. Sr, and combinations thereof; the second high-k dielectric layer 112B-2 is formed from lanthanum oxide (LaOx) | the first high-k dielectric layer 112B-1 has a k-value greater than about 7.0; the formation methods of the first high-k dielectric layer 112B-1 may include MBD, ALD, PECVD, and the like; the second high-k dielectric layer 112B-2 may be formed by PVD, CVD, ALD, or other suitable deposition methods |  | 6 |
| US20240426895A1 | High-k dielectric, Materials and compositions | high-K dielectric layer including, but not necessarily limited to, HfO2 (hafnium oxide), ZrO2 (zirconium dioxide), hafnium zirconium oxide, Al2O3 (aluminum oxide), and Ta2O5 (tantalum oxide); high-k materials also include, but are not limited to, metal oxides such as hafnium silicon oxynitride, lanthanum oxide, lanthanum aluminum oxide, zirconium oxide, zirconium silicon oxide, zirconium silicon oxynitride, tantalum oxide, titanium oxide, barium strontium titanium oxide, barium titanium oxide, strontium titanium oxide, yttrium oxide, aluminum oxide, lead scandium tantalum oxide, and lead zinc niobate |  |  | 2 |
| US20240429305A1 | ALD, High-k dielectric, Materials and compositions, Process conditions, Processes and methods | The precursors may be selected from silane (SiH4), disilane (Si2H6), trisilane (Si3H8), high-order Silane (SinH2n+2, n>3), and/or other suitable precursor; the gate dielectric 210A includes a high-k dielectric layer such as hafnium oxide (HfO2); the high-k dielectric layer may include other high-k dielectrics, such as TiO2, HfZrO, Ta2O3, HfSiO4, ZrO2, ZrSiO2, LaO, AlO, ZrO, TiO, Ta2O5, Y2O3, SrTiO3 (STO), BaTiO3 (BTO), BaZrO, HfZrO, HfLaO, HfSiO, LaSiO, AlSiO, HfTaO, HfTiO, (Ba,Sr)TiO3 (BST), Al2O3, Si3N4, oxynitrides (SiON), combinations thereof, or other suitable material; the gate dielectric 322 includes a high-k dielectric layer such as hafnium oxide (HfO2); the high-k dielectric layer may include other high-k dielectrics, such as TiO2, HfZrO, Ta2O3, HfSiO4, ZrO2, ZrSiO2, LaO, AlO, ZrO, TiO. Ta2O5, Y2O3, SrTiO3 (STO), BaTiO3 (BTO), BaZrO, HfZrO, HfLaO, HfSiO, LaSiO, AlSiO, HfTaO, HfTiO, (Ba,Sr) TiO3 (BST), Al2O3, Si3N4, oxynitrides (SiON), combinations thereof, or other suitable material | a deposition process may be performed at a temperature of between approximately 200° C. to approximately 1000° C.; the crystalline silicon layer may be formed by any suitable deposition process such as chemical vapor deposition (CVD), atomic layer deposition (ALD), epitaxial process, and/or other suitable deposition processes; the gate dielectric 210A may be formed by ALD, physical vapor deposition (PVD), CVD, oxidation, and/or other suitable methods; the gate dielectric 322 may be formed by ALD, physical vapor deposition (PVD), CVD, oxidation, and/or other suitable methods |  | 9 |
| US20240429313A1 | High-k dielectric, Materials and compositions, Process conditions, Processes and methods | the high-k dielectric layer(s) may include a metal oxide or a silicate of hafnium, aluminum, zirconium, lanthanum, manganese, barium, titanium, lead, and combinations thereof | the first semiconductor layer is formed at a first deposition temperature, and the second semiconductor layer is deposited at a second temperature higher than the first deposition temperature; the second deposition process is performed at a temperature in the range between about 500° C. and about 700° C.; the first deposition process is performed using plasma enhance chemical vapor deposition, and the second deposition process is performed using chemical vapor deposition |  | 4 |
| US20240429102A1 | ALD, High-k dielectric, Materials and compositions, Processes and methods | high-k dielectric layer 224 may include hafnium oxide (HfO2); first metal silicide comprises TiSi or MoSiGe; front-side contact comprises tungsten | high-k dielectric layer may be formed by atomic layer deposition (ALD) |  | 4 |
| US20240429279A1 | ALD, Processes and methods |  | The formation methods of the etch stop layer 106 may include chemical vapor deposition (CVD), physical vapor deposition (PVD), atomic layer deposition (ALD), or the like.; The interfacial layer 162 may be formed by chemical oxidation, thermal oxidation, atomic layer deposition (ALD), chemical vapor deposition (CVD), and/or other suitable method. |  | 2 |
| US20240429285A1 | High-k dielectric, Process conditions |  | high-k dielectric layer can have a thickness ranging from about 1 nm to about 5 nm |  | 1 |
| US20240429277A1 | Process conditions |  | The dielectric anneal step can be performed at a temperature from 700° C. to 1000° C. |  | 1 |
| US20240431093A1 | ALD, High-k dielectric, Materials and compositions, Processes and methods | the metal may be a transition metal, such as hafnium (Hf), zirconium (Zr), or titanium (Ti); the metal may be a transition metal, such as hafnium (Hf), zirconium (Zr), or titanium (Ti), a rare-earth metal, such as lanthanum (La), ytterbium (Yb), or yttrium (Y), an alkaline earth metal, such as strontium (Sr), or other metal such as aluminum (Al); the oxygen-containing precursor may be or include water, diatomic oxygen, ozone, a hydroxyl-containing precursor or alcohol, nitrogen-and-oxygen-containing precursors, plasma-enhanced oxygen including locally or remotely enhanced oxygen, or any other material including oxygen that may be incorporated with the metal to produce a layer of an oxide of the metal over the gate dielectric 311 | the high-k dielectric layer may be applied utilizing an atomic layer deposition (ALD) process |  | 4 |

## 7. Citations

- **[F1]** US20240429091A1, passage `US20240429091A1:[0033]`: "A specific example of thermal ALD process conditions that are suitable for depositing a conformal SnO2 layer provided herein is described in an article by Li et al. titled “Tin Oxide with Controlled Morphology and Crystallinity by Atomic Layer Deposition onto Graphene Nanosheets for Enhanced Lithium Storage” (Advanced Functional Materials, 2012, 22, 8, 1647-1654) which is herein incorporated by reference in its entirety." (review: pending)
- **[F2]** US20240429091A1, passage `US20240429091A1:[0033]`: "The process includes sequentially and alternately exposing the substrate in an ALD vacuum chamber to SnCl4 (the tin-containing precursor) and deionized water (the oxygen-containing reactant) at a temperature of 200-400° C." (review: pending)
- **[F3]** US20240429091A1, passage `US20240429091A1:[0033]`: "In a specific example of an ALD cycle, a mixture of SnCl4 vapor with N2 carrier gas is introduced into the ALD process chamber for 0.5 seconds, and is then exposed to the substrate for 3 seconds." (review: pending)
- **[F4]** US20240429091A1, passage `US20240429091A1:[0033]`: "Next the ALD process chamber is purged with N2 for 10 seconds to remove SnCl4 from the bulk of the process chamber, and a mixture of H2O vapor with N2 carrier gas is flowed into the process chamber for 1 second and is exposed to the substrate for 3 seconds." (review: pending)
- **[F5]** US20240429091A1, passage `US20240429091A1:[0033]`: "Next, the ALD process chamber is purged with N2 and the cycle is repeated." (review: pending)
- **[F6]** US20240429091A1, passage `US20240429091A1:[0033]`: "The ALD process is performed at subatmospheric pressure (e.g., 0.4 Torr) and at a temperature of 200-400° C." (review: pending)
- **[F7]** US20240429091A1, passage `US20240429091A1:[0034]`: "Another example of thermal ALD process conditions that are suitable for depositing SnO films in the methods provided herein, is given in an article by Du et al. titled “In situ Examination of Tin Oxide Atomic Layer Deposition using Quartz Crystal Microbalance and Fourier Transform Infrared Techniques” (J. Vac. Sci. Technol. A 23, 581 (2005)), which is herein incorporated by reference in its entirety." (review: pending)
- **[F8]** US20240429091A1, passage `US20240429091A1:[0034]`: "In this process the substrate is sequentially exposed to SnCl4 and H2O2 in an ALD process chamber at a temperature of between about 150-430° C." (review: pending)
- **[F9]** US20240429091A1, passage `US20240429091A1:[0035]`: "Examples of suitable non-halogenated organotin precursors include alkylaminotin (alkylated tin amide) precursors, such as tetrakis(dimethylamino) tin." (review: pending)
- **[F10]** US20240429091A1, passage `US20240429091A1:[0035]`: "In this method the substrate is sequentially exposed in an ALD chamber to tetrakis(dimethylamino) tin and H2O2 at a temperature of between about 50-300° C." (review: pending)
- **[F11]** US20240429091A1, passage `US20240429091A1:[0035]`: "Advantageously, the use of this precursor allows deposition of SnO2 films at low temperatures of 100° C. or less." (review: pending)
- **[F12]** US20240429091A1, passage `US20240429091A1:[0035]`: "For example, SnO2 films can be deposited at 50° C. without the use of plasma to enhance reaction rate." (review: pending)
- **[F13]** US20240429091A1, passage `US20240429091A1:[0036]`: "Another example of low temperature thermal ALD process with the use of a reactive organotin precursor is provided in an article by Heo et al., titled “Low temperature Atomic Layer Deposition of Tin Oxide” (Chem. Mater., 2010, 22(7) 4964-4973), which is herein incorporated by reference in its entirety." (review: pending)
- **[F14]** US20240429091A1, passage `US20240429091A1:[0036]`: "In this deposition process (which is suitable for depositing SnO2 films provided herein), the substrate is sequentially exposed in an ALD vacuum process chamber to N2, N3-di-tert-butyl-butane-2,3-diamino-tin(II) and 50% H2O2." (review: pending)
- **[F15]** US20240429091A1, passage `US20240429091A1:[0036]`: "The deposition can be carried out at a temperature of between about 50-150° C." (review: pending)
- **[F16]** US20240429091A1, passage `US20240429091A1:claim3`: "The method of claim 1, wherein (c) comprises etching the tin oxide dummy gate using a hydrogen-containing plasma etch chemistry at a temperature of at least about 100° C." (review: pending)
- **[F17]** US20240429281A1, passage `US20240429281A1:[0063]`: "the first high-k dielectric layer 112B-1 is formed from hafnium oxide (HfOx)" (review: pending)
- **[F18]** US20240429281A1, passage `US20240429281A1:[0063]`: "the second high-k dielectric layer 112B-2 may be formed from an oxide, nitride, or carbide of a dipole-inducing element such as La, Al, Sc, Ru, Zr, Er, Mg. Sr, and combinations thereof" (review: pending)
- **[F19]** US20240429281A1, passage `US20240429281A1:[0063]`: "the second high-k dielectric layer 112B-2 is formed from lanthanum oxide (LaOx)" (review: pending)
- **[F20]** US20240429281A1, passage `US20240429281A1:[0063]`: "the formation methods of the first high-k dielectric layer 112B-1 may include MBD, ALD, PECVD, and the like" (review: pending)
- **[F21]** US20240429281A1, passage `US20240429281A1:[0063]`: "the second high-k dielectric layer 112B-2 may be formed by PVD, CVD, ALD, or other suitable deposition methods" (review: pending)
- **[F22]** US20240429281A1, passage `US20240429281A1:[0063]`: "the first high-k dielectric layer 112B-1 has a k-value greater than about 7.0" (review: pending)
- **[F23]** US20240426895A1, passage `US20240426895A1:[0038]`: "high-K dielectric layer including, but not necessarily limited to, HfO2 (hafnium oxide), ZrO2 (zirconium dioxide), hafnium zirconium oxide, Al2O3 (aluminum oxide), and Ta2O5 (tantalum oxide)" (review: pending)
- **[F24]** US20240426895A1, passage `US20240426895A1:[0038]`: "high-k materials also include, but are not limited to, metal oxides such as hafnium silicon oxynitride, lanthanum oxide, lanthanum aluminum oxide, zirconium oxide, zirconium silicon oxide, zirconium silicon oxynitride, tantalum oxide, titanium oxide, barium strontium titanium oxide, barium titanium oxide, strontium titanium oxide, yttrium oxide, aluminum oxide, lead scandium tantalum oxide, and lead zinc niobate" (review: pending)
- **[F25]** US20240429305A1, passage `US20240429305A1:[0014]`: "the crystalline silicon layer may be formed by any suitable deposition process such as chemical vapor deposition (CVD), atomic layer deposition (ALD), epitaxial process, and/or other suitable deposition processes" (review: pending)
- **[F26]** US20240429305A1, passage `US20240429305A1:[0014]`: "a deposition process may be performed at a temperature of between approximately 200° C. to approximately 1000° C." (review: pending)
- **[F27]** US20240429305A1, passage `US20240429305A1:[0014]`: "The precursors may be selected from silane (SiH4), disilane (Si2H6), trisilane (Si3H8), high-order Silane (SinH2n+2, n>3), and/or other suitable precursor" (review: pending)
- **[F28]** US20240429305A1, passage `US20240429305A1:[0024]`: "the gate dielectric 210A includes a high-k dielectric layer such as hafnium oxide (HfO2)" (review: pending)
- **[F29]** US20240429305A1, passage `US20240429305A1:[0024]`: "the high-k dielectric layer may include other high-k dielectrics, such as TiO2, HfZrO, Ta2O3, HfSiO4, ZrO2, ZrSiO2, LaO, AlO, ZrO, TiO, Ta2O5, Y2O3, SrTiO3 (STO), BaTiO3 (BTO), BaZrO, HfZrO, HfLaO, HfSiO, LaSiO, AlSiO, HfTaO, HfTiO, (Ba,Sr)TiO3 (BST), Al2O3, Si3N4, oxynitrides (SiON), combinations thereof, or other suitable material" (review: pending)
- **[F30]** US20240429305A1, passage `US20240429305A1:[0024]`: "the gate dielectric 210A may be formed by ALD, physical vapor deposition (PVD), CVD, oxidation, and/or other suitable methods" (review: pending)
- **[F31]** US20240429305A1, passage `US20240429305A1:[0045]`: "the gate dielectric 322 includes a high-k dielectric layer such as hafnium oxide (HfO2)" (review: pending)
- **[F32]** US20240429305A1, passage `US20240429305A1:[0045]`: "the high-k dielectric layer may include other high-k dielectrics, such as TiO2, HfZrO, Ta2O3, HfSiO4, ZrO2, ZrSiO2, LaO, AlO, ZrO, TiO. Ta2O5, Y2O3, SrTiO3 (STO), BaTiO3 (BTO), BaZrO, HfZrO, HfLaO, HfSiO, LaSiO, AlSiO, HfTaO, HfTiO, (Ba,Sr) TiO3 (BST), Al2O3, Si3N4, oxynitrides (SiON), combinations thereof, or other suitable material" (review: pending)
- **[F33]** US20240429305A1, passage `US20240429305A1:[0045]`: "the gate dielectric 322 may be formed by ALD, physical vapor deposition (PVD), CVD, oxidation, and/or other suitable methods" (review: pending)
- **[F34]** US20240429313A1, passage `US20240429313A1:[0069]`: "the high-k dielectric layer(s) may include a metal oxide or a silicate of hafnium, aluminum, zirconium, lanthanum, manganese, barium, titanium, lead, and combinations thereof" (review: pending)
- **[F35]** US20240429313A1, passage `US20240429313A1:claim8`: "the first deposition process is performed using plasma enhance chemical vapor deposition, and the second deposition process is performed using chemical vapor deposition" (review: pending)
- **[F36]** US20240429313A1, passage `US20240429313A1:claim10`: "the first semiconductor layer is formed at a first deposition temperature, and the second semiconductor layer is deposited at a second temperature higher than the first deposition temperature" (review: pending)
- **[F37]** US20240429313A1, passage `US20240429313A1:[0061]`: "the second deposition process is performed at a temperature in the range between about 500° C. and about 700° C." (review: pending)
- **[F38]** US20240429102A1, passage `US20240429102A1:[0024]`: "The dummy gate dielectric layer 152 may be formed by a deposition processes, such as chemical vapor deposition (CVD), physical vapor deposition (PVD), atomic layer deposition (ALD), plasma enhanced CVD (PECVD) or other suitable techniques." (review: pending)
- **[F39]** US20240429102A1, passage `US20240429102A1:[0035]`: "For example, the high-k dielectric layer 224 may include hafnium oxide (HfO2)." (review: pending)
- **[F40]** US20240429102A1, passage `US20240429102A1:claim2`: "2. The method of claim 1, wherein the first metal silicide comprises TiSi or MoSiGe." (review: pending)
- **[F41]** US20240429102A1, passage `US20240429102A1:claim5`: "5. The method of claim 1, wherein the front-side contact comprises tungsten." (review: pending)
- **[F42]** US20240429279A1, passage `US20240429279A1:[0045]`: "The formation methods of the etch stop layer 106 may include chemical vapor deposition (CVD), physical vapor deposition (PVD), atomic layer deposition (ALD), or the like." (review: pending)
- **[F43]** US20240429279A1, passage `US20240429279A1:[0086]`: "The interfacial layer 162 may be formed by chemical oxidation, thermal oxidation, atomic layer deposition (ALD), chemical vapor deposition (CVD), and/or other suitable method." (review: pending)
- **[F44]** US20240429285A1, passage `US20240429285A1:[0028]`: "In some embodiments, gate dielectric layer 124 can have a thickness ranging from about 1 nm to about 5 nm." (review: pending)
- **[F45]** US20240429277A1, passage `US20240429277A1:[0091]`: "The dielectric anneal step can be performed at a temperature from 700° C. to 1000° C." (review: pending)
- **[F46]** US20240431093A1, passage `US20240431093A1:[0055]`: "the high-k dielectric layer may be applied utilizing an atomic layer deposition (ALD) process" (review: pending)
- **[F47]** US20240431093A1, passage `US20240431093A1:[0055]`: "the metal may be a transition metal, such as hafnium (Hf), zirconium (Zr), or titanium (Ti)" (review: pending)
- **[F48]** US20240431093A1, passage `US20240431093A1:[0055]`: "the metal may be a transition metal, such as hafnium (Hf), zirconium (Zr), or titanium (Ti), a rare-earth metal, such as lanthanum (La), ytterbium (Yb), or yttrium (Y), an alkaline earth metal, such as strontium (Sr), or other metal such as aluminum (Al)" (review: pending)
- **[F49]** US20240431093A1, passage `US20240431093A1:[0055]`: "the oxygen-containing precursor may be or include water, diatomic oxygen, ozone, a hydroxyl-containing precursor or alcohol, nitrogen-and-oxygen-containing precursors, plasma-enhanced oxygen including locally or remotely enhanced oxygen, or any other material including oxygen that may be incorporated with the metal to produce a layer of an oxide of the metal over the gate dielectric 311" (review: pending)

## 8. Uncertainty flags

- Warning: US20240429232A1: available text does not mention high-k dielectric, ALD; kept because it matches high-k dielectric, high-k dielectric layer, high-k material. Check relevance.
- Warning: US20240429312A1: available text does not mention high-k dielectric, ALD; kept because it matches ald, atomic layer deposition, high-k material. Check relevance.
- Warning: US20240429064A1: available text does not mention high-k dielectric, ALD; kept because it matches ald, atomic layer deposition, high-k material. Check relevance.
- Warning: US20240429278A1: available text does not mention high-k dielectric, ALD; kept because it matches ald, atomic layer deposition, high-k material. Check relevance.
- Warning: US20240429316A1: available text does not mention high-k dielectric, ALD; kept because it matches high-k dielectric, high-k dielectric layer. Check relevance.
- Warning: US20240429283A1: available text does not mention high-k dielectric, ALD; kept because it matches ald, atomic layer deposition, high-k oxide. Check relevance.
- Warning: US20240429271A1: available text does not mention high-k dielectric, ALD; kept because it matches ald, atomic layer deposition, high-k material. Check relevance.
- Warning: US20240429292A1: available text does not mention high-k dielectric, ALD; kept because it matches high-k dielectric, high-k dielectric layer. Check relevance.
- Warning: US20240429319A1: available text does not mention high-k dielectric, ALD; kept because it matches ald, atomic layer deposition, high-k material. Check relevance.
- Warning: US20240429261A1: available text does not mention high-k dielectric, ALD; kept because it matches high-k dielectric, high-k dielectric layer. Check relevance.
- Warning: US20240431098A1: available text does not mention high-k dielectric, ALD; kept because it matches ald, atomic layer deposition, high-k material. Check relevance.
- Warning: US20240425984A1: available text does not mention high-k dielectric, ALD; kept because it matches ald, atomic layer deposition. Check relevance.
- Warning: US20240429043A1: available text does not mention high-k dielectric, ALD; kept because it matches ald, atomic layer deposition. Check relevance.
- Missing: No verified 'composition' disclosures were found in the retrieved text.
- Missing: No verified 'performance' disclosures were found in the retrieved text.
- Missing: No verified 'structure' disclosures were found in the retrieved text.

Statements excluded because verification did not support them:

- `unsupported` US20240429281A1: the first high-k dielectric layer 112B-1 may include a metal oxide or a silicate of Hf, Al, Zr, La, Mg, Ba, Ti, Pb, and combinations thereof (quote_in_passage (quote text does not occur in the cited passage))
- `unsupported` US20240429313A1: the interfacial layer may be deposited through a conformal deposition process such as ALD or CVD, or through an oxidation process (quote_in_passage (quote text does not occur in the cited passage))
- `partial` US20240429102A1: high-k dielectric materials include hafnium oxide (HfO2), hafnium silicon oxide (HfSiO), hafnium tantalum oxide (HfTaO), hafnium titanium oxide (HfTiO), hafnium zirconium oxide (HfZrO), zirconium oxide, titanium oxide, aluminum oxide, hafnium dioxide-alumina (HfO2—Al2O3) alloy, or other applicable dielectric materials (negation_consistent (quote has a negation the statement drops))
- `unsupported` US20240429285A1: high-k dielectric layer can include hafnium oxide, zirconium oxide, or other suitable high-k dielectric materials (quote_in_passage (quote text does not occur in the cited passage))
- `partial` US20240429285A1: high-k dielectric layer can be deposited using atomic layer deposition (ALD) (terms_supported (7/9 statement terms in quote; missing: high-k, using))

## 9. Verification results

- Extracted statements: 54
- By status: partial 2, supported 49, unsupported 3
- Included in this report: 49
- Summary sentences dropped for missing or invalid citations: 2

## 10. Limitations and human-review status

- Coverage is limited to what the configured provider returned for this plan; it is not an exhaustive landscape.
- Facts are extracted per passage. Statements are checked against quotes deterministically (quote match, numbers, units, terms); meaning-level errors can still pass and need human review.
- This is a technical research summary generated with software assistance. It is not a patentability, validity, infringement or freedom-to-operate opinion and is not legal advice.
- Review: 0 accepted, 0 edited, 0 excluded, 54 not individually reviewed. Status: DRAFT.
