# Scientific Models and Assumptions: sans_sequencer

## 1. Domain Background: Small-Angle Neutron Scattering (SANS)

Small-Angle Neutron Scattering (SANS) is a technique for investigating the structure of materials on nanometre to micrometre length scales ($1 \text{ nm}$ to $1000 \text{ nm}$). Neutrons interact with atomic nuclei and magnetic moments, providing contrast between isotopic species (e.g. hydrogen vs deuterium) without radiation damage.

At pulsed spallation neutron sources like ISIS (STFC Rutherford Appleton Laboratory), neutrons are produced by high-energy proton pulses striking a heavy metal target. The kinetic energy of neutrons is determined via time-of-flight (TOF):

$$\lambda = \frac{h}{m_n v} = \frac{h \cdot t_{\text{TOF}}}{m_n \cdot L}$$

where $h$ is Planck's constant, $m_n$ is the neutron mass, $v$ is velocity, $L$ is total flight path, and $t_{\text{TOF}}$ is time-of-flight.

The scattering vector magnitude $Q$ is defined as:

$$Q = \frac{4\pi}{\lambda}\sin\left(\frac{\theta}{2}\right)$$

where $\theta$ is the scattering angle.

---

## 2. Experimental Data Acquisition Paradigm

`sans_sequencer` is an experimental orchestration and sequence control system. It does not perform mathematical data reduction ($I(Q)$ extraction, 2D-to-1D radial integration) or physical model fitting ($P(Q)$, $S(Q)$); rather, it ensures rigorous, reproducible metadata tagging and hardware alignment during raw data collection.

### 2.1 Run Types and Optical Configurations

1. **SANS (Scattering Run)**:
   - Measures scattered neutron intensity on 2D area detectors (e.g., Main/Rear detector, Front detector).
   - The direct beam is absorbed by a beamstop to avoid saturating detector pixels.
   - Primary DAE mode: `event` mode (time-stamped neutron events recorded individually).

2. **TRANS (Transmission Run)**:
   - Measures the fraction of the incident beam transmitted through the sample without scattering:
     $$T(\lambda) = \frac{I_{\text{sample}}(\lambda) / M_{\text{incident}}(\lambda)}{I_{\text{direct}}(\lambda) / M_{\text{incident}}(\lambda)}$$
   - Required for absolute intensity calibration and sample self-attenuation correction.
   - The transmission monitor is moved into the beamline (or activated), and an attenuating aperture is set.
   - Primary DAE mode: `transmission`.

3. **SANS_TRANS (Simultaneous Scattering & Transmission)**:
   - Enabled when the instrument has a dedicated transmission monitor installed on the beamstop itself.
   - Implemented on **SANS2D** and **ZOOM** (`beamstop_transmission_monitor: true`).
   - Unavailable on **LARMOR** and **LOQ** (`beamstop_transmission_monitor: false`). Attempting a combined run on LARMOR raises a validation warning (`importer.py:370`).

---

## 3. Physical Quantities, Units, and Duration Models

### 3.1 Duration Units and Beam Charge Integration
In `models.py:DurationUnit`:
- `SECONDS` ($s$): Wall-clock counting time.
- `MINUTES` ($min$): Wall-clock counting time ($60 \times s$).
- `UAMPS` ($\mu\text{A}\cdot\text{h}$): Integrated proton beam charge on the spallation target.

#### Physics of $\mu\text{A}\cdot\text{h}$ (uamps):
At pulsed spallation sources, neutron flux is proportional to the integrated proton current delivered by the synchrotron to the target. Fluctuations in accelerator current, beam trips, or beam loss mean wall-clock time does not correlate directly with neutron statistics. Users therefore specify counting duration in $\mu\text{A}\cdot\text{h}$ to guarantee constant neutron fluence.

#### Estimation and Simulation Limitation:
- In `ui/formatting.py:estimate_sequence()`, wall-clock time and uamp-hours are summed separately. Because beam current varies dynamically (e.g. 160–200 $\mu\text{A}$ on Target Station 1, 40–50 $\mu\text{A}$ on Target Station 2), wall-clock duration cannot be computed a priori without assuming an average beam current.
- In `drivers/mock.py:27`, $1 \ \mu\text{A}\cdot\text{h}$ is arbitrarily mapped to 1 wall-clock second for simulation.

---

## 4. Sample Geometry and Environmental Parameters

### 4.1 Sample Geometry
Recorded in the ISIS DAE journal via `g.change_sample_par()`:
- `Geometry`:
  - `Flat Plate` (standard cuvettes / quartz cells)
  - `Cylinder` (capillaries, cans)
  - `Disc` (circular apertures)
- `Width` ($mm$): Beam illuminated width or diameter.
- `Height` ($mm$): Beam illuminated height. For `Disc`, width and height are constrained equal (`models.py:186`).
- `Thickness` ($mm$): Sample path length along the neutron beam vector. Crucial for transmission and absorption corrections:
  $$I_{\text{trans}} = I_0 e^{-\Sigma_t \cdot t}$$
  where $\Sigma_t$ is total macroscopic cross section and $t$ is thickness.

### 4.2 Sample Changer and Thermal Zones
- ISIS SANS instruments utilize dual-row sample changers:
  - Rack `T` (Top row): Changer positions e.g. `AT`, `BT`, `CT`, ...
  - Rack `B` (Bottom row): Changer positions e.g. `AB`, `BB`, `CB`, ...
- Each rack is coupled to an independent circulating fluid thermal bath (typically Julabo baths: `Julabo1_SP` and `Julabo2_SP`).
- Thermal control:
  - Setting a setpoint via `SampleEnvironmentBlock` applies `g.cset()` to the rack's bath block.
  - Optional `equilibration` duration pauses sequence progression until the sample reaches thermal equilibrium before opening the beam shutter.

---

## 5. Metadata Provenance and Downstream Data Reduction

To enable automated batch data reduction in software like **Mantid** (via `SANSReductionGUI` or automated autoreduction), the sequencer tags experimental runs with three UUIDs via EPICS sample parameters:

1. **Physical Sample Identifier (`ID` $\rightarrow$ `sample_uuid`)**:
   - Unique identifier of the physical sample material in the rack.
   - Preserved across different temperatures, orientations, and measurement types.

2. **Measurement Condition Identifier (`MEAS:ID` $\rightarrow$ `meas_id`)**:
   - Links measurements taken under identical conditions.
   - SANS and TRANS runs of the same physical sample at the same temperature and aperture share the same `MEAS:ID`.
   - Algorithm `assign_meas_ids` partitions blocks by:
     $$\text{Key} = (sample\_uuid, rack\_temperature, thermal\_epoch, setup\_signature)$$
   - Thermal Epoch: By default (`new_meas_id=True`), revisiting a previous temperature (e.g. during a thermal cooling cycle) allocates a new epoch and new `MEAS:ID`, distinguishing the heating path from the cooling path.

3. **Background Reference Identifier (`MEAS:SUBID` $\rightarrow$ `background_uuid`)**:
   - UUID of the solvent, empty cell, or buffer measurement that must be subtracted from this sample during reduction:
     $$I_{\text{corrected}} = \left(\frac{I_{\text{sample}}}{T_{\text{sample}}}\right) - \left(\frac{I_{\text{background}}}{T_{\text{background}}}\right)$$

---

## 6. Identified Scientific Ambiguities and Risks

1. **Loop-Scoped Dynamic Temperatures**:
   - `assign_meas_ids` inspects the block tree without expanding loops (`blocktree.py:101`). If temperature blocks exist inside a loop, the static assignment cannot produce distinct `MEAS:ID`s for different iterations of the same `SampleBlock` instance.
2. **Missing Reduction and Scientific Model Code**:
   - The directories `reduction/` and `scientific/` contain only `AGENTS.md` instructions. No data reduction, transmission calculation, or fitting code is currently present in this repository.
3. **Unvalidated Instrument Profiles**:
   - All instrument profiles (`instruments/*.yaml`) explicitly state:
     `# PLACEHOLDERS to be confirmed with ISIS instrument scientists before live use.`
   - Temperature ranges ($-10.0^\circ\text{C}$ to $120.0^\circ\text{C}$), detector distances ($4000\text{ mm}$), and motor block names (`SamplePos`) require formal verification against each physical beamline configuration.
