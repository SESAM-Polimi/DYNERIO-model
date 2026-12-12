# DYNERIO

**Dynamic Extraction and Recycling Input–Output**

DYNERIO links energy transition pathways to demand for raw materials, recycling and primary extraction. This repository brings together a reproducible example of the framework and its research applications.

## Start here

The [CVXLab concept](concept/) reproduces the two-region example from the supplementary materials of Rinaldi, Rocco and Colombo (2023). It runs **MRIO → CapStock → dynER** in sequence and checks **2,306 output values** against the published workbook. Download the workbook from the publisher and follow the [concept README](concept/#run-the-example) to run and verify the example locally. [Article and supplementary materials](https://doi.org/10.1016/j.resconrec.2023.106900)

## Research applications

| Application | Implementation |
| --- | --- |
| [**Global energy transition, IIOA 2023**](applications/iioa-2023/) | The CVXLab port links the two published energy pathways to a multi-regional supply–use model and estimates demand, extraction and recycling for six materials. The case directory includes the original Python scripts, input data and plots. |
| [**ENTICE Task 3.5**](applications/entice/) | The CVXLab application connects T4.2 generation scenarios to CapStock and dynER, with post-solve CGE comparisons and dashboards generated from local data. |

Each application has its own directory under `applications/`, along with its dependencies, data sources and instructions.

## License and citations

The Python software is available under the [MIT License](LICENSE). See the [concept’s license and source notes](concept/#license) for the scope of its license and the terms of the workbooks and benchmark data. Each application has its own citation.
