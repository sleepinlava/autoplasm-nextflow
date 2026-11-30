# AutoPlasm (Nextflow)

## 1. Repository Overview

AutoPlasm is a metagenomic plasmid analysis pipeline built with Nextflow DSL2,
with `nextflow run` as its entry point. Starting from sequencing reads or existing
assemblies, it identifies candidate plasmids, assesses structural evidence,
performs typing, functional annotation, and sequence comparisons, and generates
summary tables and analysis reports. Optional analyses include plasmid binning,
host association, and abundance comparisons across samples.

The repository uses a modular design. The main workflow selects a subworkflow
for the input platform, and individual tools run as modules enabled through
parameters. Tools with existing nf-core implementations use versions vendored
in this repository; custom modules and scripts connect specialized plasmid tools,
statistics, and reporting. Nextflow manages task dependencies, caching, and
resuming runs. Configuration files specify software environments and database paths.

| Path | Purpose |
|---|---|
| [main.nf](main.nf) | Entry point, parameter validation, samplesheet parsing, and platform routing |
| [nextflow.config](nextflow.config), `conf/` | Default parameters, execution environments, resources, and tool configuration |
| `subworkflows/` | Platform workflows and subworkflows for detection, annotation, quantification, and other analyses |
| `modules/nf-core/`, `modules/` | Vendored nf-core modules and custom tool modules |
| `lib/`, `bin/` | Input and resource handling, result integration, statistics, and reporting scripts |
| `envs/`, `containers/` | Software environment definitions and selected container build files |
| `assets/` | Samplesheet documentation, examples, and report templates |
| `docs/`, `tests/` | Design and tool interface documentation, regression tests, and validation materials |

Five input modes are supported. Select one per run with `--platform`:

| Mode | Input and analysis route |
|---|---|
| `illumina` | Paired short reads; fastp quality control followed by MEGAHIT (default) or metaSPAdes assembly |
| `ont` | ONT FASTQ, BAM, or POD5; long-read quality control followed by metaFlye assembly, with optional medaka polishing |
| `pacbio_hifi` | HiFi FASTQ or BAM; HiFiAdapterFilt processing followed by hifiasm-meta assembly |
| `hybrid` | Paired short reads and ONT long reads; hybrid assembly with OPERA-MS (default) or hybridSPAdes |
| `assembly` | Existing assembly FASTA; proceeds directly to assembly assessment and plasmid analysis |

Core analyses after assembly include geNomad plasmid detection, consensus
integration, and structural evidence assessment. Defaults also include
PlasmidFinder/MOB-typer typing, Bakta/AMRFinderPlus/ISEScan/IntegronFinder
annotation, and MMseqs2 sequence comparisons. PLASMe, PlasX, Platon, plasmid
binning, metagenome-assembled genome (MAG) analysis, host association, DESeq2,
and FastSpar network analysis can be enabled as needed.

Modes with read inputs also support abundance quantification. For analyses
across samples, assemblies from all samples form a shared reference, with
identical sequences and reverse complements deduplicated before read remapping
to produce a common feature matrix. Cross-sample quantification in `hybrid`
mode uses short reads only. The `assembly` mode skips read quality control,
coverage, abundance, MAG analysis, host association, and cross-sample abundance
statistics.

geNomad, PLASMe, PlasX, and Platon are enabled by default, with strict majority
voting (at least three positive votes out of four). Consensus scores,
circular candidates, and host associations provide candidate evidence.
Shared-reference quantification represents sequence-feature abundance; the
MMseqs2 comparison catalogue is separate from the quantification reference.

## 2. Running the Analysis Pipeline

### 2.1 Prepare the environment and databases

Run the commands below from the repository root. Install Nextflow and a
compatible Java runtime; repository validation records include Nextflow 26.10.0
with Java 21. Start with `-profile conda` or `-profile mamba`, with the corresponding
Conda/Mamba installation available. Module environments are defined in
`modules/nf-core/` and `envs/`.

The `docker`, `podman`, and `singularity` profiles are also available. Prepare
the images required by the selected modules before running; custom module images
may require local builds. ONT POD5 inputs require Dorado on `PATH`. The default
hybrid assembler, OPERA-MS, also requires manual installation; alternatively,
select `--hybrid_assembler hybridspades`.

Prepare databases in advance; the pipeline does not download them automatically.
The default analysis with read inputs requires these database paths:

| Parameter | Purpose |
|---|---|
| `--genomad_db` | geNomad database; required for all platforms |
| `--bakta_db` | Bakta annotation database |
| `--amrfinderplus_db` | AMRFinderPlus database; point to a prepared version directory such as `latest/` |
| `--mob_suite_db` | MOB-typer database |
| `--metaphlan_db` | MetaPhlAn community profiling database; this analysis is skipped by default in `assembly` mode |

The other three default detectors also require `--platon_db`, `--plasme_db`,
`--plasme_dir`, `--plasx_anvio_source`, `--plasx_source`, `--plasx_cog_db`,
`--plasx_pfam_db`, `--plasx_profiles`, and `--plasx_model`. Put these prepared
resource paths in `detection-resources.config` using `params.<name> = <path>`
assignments. This configuration file is required by the examples below.
Optional tools require further resources such as `--card_db` for RGI, `--checkm2_db` for CheckM2,
and `--gtdbtk_db` for GTDB-Tk. See [nextflow.config](nextflow.config) for all
parameters and the [tool interface documentation](docs/tool-audit/contracts/)
for specialized resource requirements.

### 2.2 Create a samplesheet

The samplesheet must be a TSV file with a header row and actual tab separators.
Absolute paths are recommended for input files. Each `sample_id` must be unique
and match `[A-Za-z0-9][A-Za-z0-9_.-]*`. The `group` column defines groups for
cross-sample analyses.

Create an example paired short-read samplesheet from the repository root with
the following command. Replace the example input paths before running the pipeline:

```bash
printf 'sample_id\tgroup\tread1\tread2\nS1\tcase\t/data/S1_R1.fastq.gz\t/data/S1_R2.fastq.gz\nS2\tcontrol\t/data/S2_R1.fastq.gz\t/data/S2_R2.fastq.gz\n' > samples.tsv
```

Required input columns depend on the platform:

| `--platform` | Samplesheet input columns |
|---|---|
| `illumina` | `read1`, `read2` |
| `ont` | One of `long_reads`, `bam`, or `pod5` |
| `pacbio_hifi` | `long_reads` or `bam` |
| `hybrid` | `read1`, `read2`, plus one long-read input: `long_reads`, `bam`, or `pod5` |
| `assembly` | `assembly` |

When multiple long-read inputs are supplied for ONT/hybrid, priority is
`pod5 → bam → long_reads`. A samplesheet `platform` column is informational;
the command-line `--platform` selects the actual mode.
To remove host reads, set the per-sample `host_reference` column or pass
`--host_reference /data/host.fasta` globally. Per-sample settings take precedence.
See the [samplesheet format](assets/samplesheet_schema.md) for all columns.

### 2.3 Start and resume an analysis

Example using the default Illumina analysis:

```bash
nextflow run . \
    -c detection-resources.config \
    -profile conda \
    --platform illumina \
    --samplesheet samples.tsv \
    --outdir results/run1 \
    --genomad_db /db/genomad \
    --bakta_db /db/bakta \
    --amrfinderplus_db /db/amrfinderplus/latest \
    --mob_suite_db /db/mob_suite \
    --metaphlan_db /db/metaphlan
```

For existing assemblies, prepare `assemblies.tsv` with `sample_id` and `assembly`
columns, then run:

```bash
nextflow run . \
    -c detection-resources.config \
    -profile conda \
    --platform assembly \
    --samplesheet assemblies.tsv \
    --outdir results/assembly_run \
    --genomad_db /db/genomad \
    --bakta_db /db/bakta \
    --amrfinderplus_db /db/amrfinderplus/latest \
    --mob_suite_db /db/mob_suite
```

Use the same command structure for ONT, HiFi, and hybrid analyses, replacing
`--platform`, the samplesheet, and the output directory, and preparing the
corresponding inputs and software. The hybrid long-read route currently assumes ONT reads.

To resume an interrupted run, append `-resume` to the original command. Keep
`.nextflow/` and `work/` in the launch directory so eligible cached tasks can be
reused. Use a separate `--outdir` for each independent analysis to distinguish results.

### 2.4 Customize the analysis

Pass tool lists as comma-separated strings, for example:
`--plasmid_detection_tools 'genomad,platon' --platon_db /db/platon`.
An empty string disables a tool list, for example `--plasmid_binning_tools ''`.
geNomad is mandatory.

| Purpose | Parameters and default behavior |
|---|---|
| Change assembler | `--short_read_assembler metaspades`; hybrid mode also supports `--hybrid_assembler hybridspades` |
| Select plasmid detectors | All four are enabled by default. `--plasmid_detection_tools 'genomad,platon'` explicitly selects a two-tool subset, whose strict majority requires both votes |
| Choose a consensus strategy | `--consensus_method majority_vote` (default); alternatives are `intersection`, `single_tool`, and `weighted_vote` |
| Enable plasmid binning | `--plasmid_binning_tools` accepts `plasmaag`, `gplas2`, `mob_recon`, or `recycler`; disabled by default |
| Enable MAG analysis | For example, `--mag_tools 'metabat2,checkm2,gtdbtk'`, with required databases; combinations of multiple binners must explicitly include `das_tool` |
| Enable host association | `--host_plasmid_linking true`; the default method is `co_abundance` and requires read quantification results |
| Enable FastQC | `--run_fastqc true`; MultiQC is enabled by default but is currently unavailable in the HiFi route |
| Configure cross-sample statistics | Candidate-plasmid contig diversity is enabled by default; internal differential analysis is disabled; `--min_diversity_samples 3`, `--min_group_replicates 3` |
| Enable DESeq2 | `--run_differential_deseq2 true`; uses the plasmid integer count table and a `~ group` model |
| Enable network analysis | `--run_network true`; defaults to `--network_min_samples 20`, with additional requirements such as feature count after filtering |

`gplas2` and `recycler` require graphs generated by metaSPAdes or hybridSPAdes
in the same run. PlasMAAG currently supports Illumina mode only and requires
`--plasmaag_source`. CRISPR host association is not implemented. The `sequence`
method currently retains exploratory TETRA scores without producing host links.
Check deployment and input requirements before enabling optional tools.

### 2.5 Inspect the results

Results are published to `--outdir`, which defaults to `results/plasmid_analysis`.
Directories are generated according to the enabled branches and available inputs:

| Output directory | Contents |
|---|---|
| `00_input_validation/`, `01_qc/` | Input conversion, quality control, and host read removal results |
| `02_assembly/`, `03_assembly_qc/` | Assemblies, coverage, assembly quality assessment, and optional polishing results |
| `04_plasmid_detection/` | Plasmid predictions, consensus results, and structural evidence |
| `05_plasmid_binning/`, `06_plasmid_typing/` | Optional binning and plasmid typing results |
| `07_host_prediction/` | Community profiling, optional MAG analysis, and host association results |
| `08_annotation/`, `09_comparative_genomics/` | Functional annotation and sequence comparison results |
| `10_abundance/`, `tables/` | Local and shared-reference quantification, merged abundance tables, and sample states |
| `11_diversity/`, `12_network/` | Eligible diversity, differential analysis, and optional network results |
| `report/` | Analysis summary reports, methods, and report input manifests |
| `pipeline_info/` | Nextflow execution report (`report.html`) and timeline (`timeline.html`) |

Start with the analysis reports in `report/`, then inspect tool outputs, status
tables, and execution records in `pipeline_info/`. Missing results may reflect
a disabled feature, no candidate inputs, or insufficient samples; consult the
corresponding status records to determine the reason.


### Candidate evidence and statistics scope

The default decision method is `majority_vote`, with geNomad, PLASMe, PlasX,
and Platon enabled. A strict majority (3 of 4) is required. Each tool has one
vote; weights do not affect this method. The three other tools can select a
contig without geNomad support, while geNomad alone cannot select it. A 2:2 tie
is not selected. All four tool environments and databases must be configured.
If a different tool subset is explicitly selected, the threshold is strictly
more than half of that active subset; disabled tools are not voters.
Missing per-contig calls do not count as positive votes or reduce the active
tool denominator; missing positive-list entries are `unknown`, not chromosome
calls or negative votes. `consensus_method` records the effective selection rule;
`requested_method`, `active_tools`, `unknown_tools`, and `evidence_status` preserve
its context. Legacy consensus filenames remain for compatibility.

Diversity and optional internal differential analysis now consume only the shared
candidate-plasmid contig subset, with an explicit `plasmid_id` input contract.
Outputs are under `11_diversity/candidate_plasmid_contigs/`; full-contig tables remain
available in `tables/`, but are not silently used for these analyses. Feature units
are exact-sequence contigs, not complete plasmids or families. `input_table_md5` is the
input measurement-table checksum (not a sequence-catalogue hash). Bray-Curtis uses
TSS coverage proportions; distances involving zero-total samples are NA.
Internal Welch tests are disabled by default and remain exploratory when enabled:
switching the feature table does not correct confounding or repeated measurements.
