"""Other options + quarry water calculator — run via app.py."""
from __future__ import annotations

import streamlit as st

GAL_TO_M3 = 0.00378541
KWH_PER_MJ = 1 / 3.6

st.title("Other options, and what to do with a quarry full of water")

tab_q, tab_alt = st.tabs(["Quarry water calculator", "Other energy options for this area"])

# ------------------------------------------------------------ quarry -----
with tab_q:
    st.markdown("A flooded quarry sitting 30–40 m below a house or an industrial site can be used in four ways. "
                "Adjust the numbers to match your site.")
    c = st.columns(4)
    gal = c[0].number_input("Water volume (gallons)", 10_000, 50_000_000, 400_000, step=50_000)
    drop = c[1].number_input("Height from water up to buildings (m)", 1.0, 200.0, 35.0, step=1.0)
    area_ac = c[2].number_input("Water surface area (acres)", 0.05, 50.0, 0.4, step=0.05,
                                help="Best guess is fine — it only affects the floating-solar estimate.")
    dT = c[3].number_input("Allowed water temperature swing (°C)", 1.0, 10.0, 5.0, step=0.5,
                           help="How far you'd let the quarry cool in winter, or warm in summer, from heat-pump use.")

    V = gal * GAL_TO_M3
    st.caption(f"{gal:,.0f} gal = {V:,.0f} m³ — roughly a {V ** (1/3):.0f} m cube of water.")

    # 1. pumped storage
    gross_kwh = 1000 * 9.81 * drop * V / 3.6e6
    rt = 0.70
    usable = gross_kwh * rt
    # 2. thermal
    thermal_kwh = V * 4.186 * dT * KWH_PER_MJ  # MJ/m3K * m3 * K
    cop = 3.5
    heat_delivered = thermal_kwh * cop / (cop - 1)  # heat-pump output when extracting thermal_kwh from water
    # 3. floating PV
    pv_kw = area_ac * 0.6 * 4046.86 * 0.20  # 60% coverage, ~200 W/m2 module density
    pv_kwh = pv_kw * 1250

    st.subheader("1 · Pumped-hydro storage: technically possible, but too small to be worth it")
    k1, k2, k3 = st.columns(3)
    k1.metric("Energy in one full cycle", f"{usable:,.0f} kWh", help=f"Gross {gross_kwh:,.0f} kWh × 70% round trip")
    k2.metric("≈ home batteries", f"{usable / 13.5:,.1f}", help="13.5 kWh per typical wall battery")
    k3.metric("≈ days of an average VA home", f"{usable / 30:,.1f}", help="~30 kWh/day")
    st.markdown(
        f"Storing energy with gravity means pumping water **up** to a second reservoir at the buildings, then letting "
        f"it fall back through a turbine. With {gal:,.0f} gallons and {drop:.0f} m of height that's about "
        f"{usable:,.0f} kWh per cycle. It also requires building a tank or pond of the same size up top, plus a "
        f"pump-turbine and a penstock. Lithium batteries holding the same energy are cheaper, smaller and more efficient. "
        f"Gravity storage only pays off when **height × volume** is about 1,000× larger than this."
    )

    st.subheader("2 · Heat source and sink for a water-source heat pump: the strongest option")
    k1, k2, k3 = st.columns(3)
    k1.metric(f"Heat stored per {dT:g} °C swing", f"{thermal_kwh:,.0f} kWh")
    k2.metric("Heating delivered (COP 3.5)", f"{heat_delivered:,.0f} kWh")
    k3.metric("≈ homes' annual heating", f"{heat_delivered / 18000:,.1f}",
              help="A typical central-Virginia house needs very roughly 15,000–20,000 kWh of heat a year")
    st.markdown(
        f"""
Water stores about 3,500 times more heat per degree than air by volume. A deep quarry also stays near
**12–15 °C year-round** below the surface layer, and groundwater, the rock walls and the sun keep recharging it. That
makes it an excellent heat-pump loop:

- **Heating:** a water-source heat pump draws heat from the quarry. With COP 3.5–4, it delivers 3.5–4 kWh of heat
  for each kWh of electricity, about twice as efficient as an air-source heat pump on a cold January night.
- **Cooling:** summer heat is dumped into cool water instead of hot air, which cuts AC energy by 30–50%. For an
  industrial site, 12–15 °C water can often cool equipment, server rooms or process loads **with no compressor at
  all**, using only a circulating pump ("free cooling").
- **Use a closed loop. The {drop:.0f} m lift barely matters with one.** Sink HDPE coils or slim plate exchangers in
  the quarry and pump a sealed glycol loop. The fluid going down balances the fluid coming up, so the pump only has
  to overcome friction. An *open* loop that lifts quarry water {drop:.0f} m continuously would need roughly
  {1000 * 9.81 * drop * 0.0019 / 0.5 / 1000:.1f} kW of pumping per 30 gpm. That wastes a large share of what the heat
  pump saves.
- **Sizing:** {gal:,.0f} gallons is in the range of a residential to small-commercial pond loop. A rough rule is
  ~1 acre-ft (326,000 gal) or more for 5–10 tons of heat pump, depending on depth and recharge.
- **Cost:** a closed pond loop typically costs far less than drilling the 3–5 boreholes a conventional geothermal
  system would need, because the expensive hole is already dug.
"""
    )

    st.subheader("3 · Floating solar")
    k1, k2 = st.columns(2)
    k1.metric("Possible array", f"{pv_kw:,.0f} kW", help="60% of surface covered, ~200 W/m²")
    k2.metric("Annual output", f"{pv_kwh / 1000:,.0f} MWh", help="~1,250 kWh/kW/yr in central VA, before shading")
    st.markdown("Quarry walls shade the water for part of the day, so check sun hours on site. The water cools the "
                "panels slightly and keeps the array off good land, but floats and anchoring cost more than a ground "
                "mount. Usually only worth it when nearby land is scarce.")

    st.subheader("4 · Fire-protection and resilience water")
    st.markdown(f"""
{gal:,.0f} gallons is a large fire supply. A rural tanker carries 2,000–3,500 gallons, and 250,000 gallons can feed
a fire engine for 4+ hours.

- A **dry hydrant** (a fixed suction pipe the fire department can draft from) costs little. It can improve the
  insurance (ISO) rating for nearby buildings, and it's useful to the whole community. Ask the local volunteer fire
  company about it.
- A small solar-plus-battery pump can also provide **irrigation and backup water** when the grid is down.
""")

    st.info("**If water flows *out* of the quarry and can drop to a lower outlet, that is a micro-hydro resource.** "
            "There, the steady flow rate matters, not the stored volume: 100 gpm falling 30 m makes ~1 kW. Measure "
            "the outflow before ruling it in or out.")

# --------------------------------------------------------- alternatives --
with tab_alt:
    st.markdown("""
Ranked roughly by how well each option fits Albemarle and Nelson:

| Option | Fit here | Why |
|---|---|---|
| **Solar PV** (roof, ground, agrivoltaic, carports) | ★★★★★ | ~1,250–1,400 kWh/kW/yr. The cheapest new electricity almost anywhere in both counties, and it works on any unshaded south-, east- or west-facing roof or field. |
| **Ground- / water-source heat pumps** | ★★★★★ | Cuts energy use instead of generating it, but often the biggest saving for a home or business. Shallow ground here is ~13 °C year-round, and quarries and ponds make it cheaper. |
| **Batteries** (with solar) | ★★★★ | Backup power, plus shifting solar output to evening peaks under time-of-use rates. |
| **Micro-hydro** | ★★★ (site-specific) | Excellent where it exists (it runs day and night), but only on steep streams with year-round flow, mostly along the Blue Ridge. See the Micro-hydro page. |
| **Wood / biomass heat** | ★★★ | Both counties are heavily forested. Modern wood-chip or pellet boilers suit farms, schools and small industry, and forestry residue is local fuel. |
| **Solar hot water** | ★★ | Works well, but PV plus a heat-pump water heater has mostly overtaken it. |
| **Small wind** | ★★ (ridge-tops only) | Most of the area has too little wind below ~40 m. See the Small wind page. |
| **Biogas** (anaerobic digestion) | ★ | Needs a large dairy or a steady food-waste stream, which are rare here. |
| **Deep geothermal power** | ✗ | Virginia's heat flow is far too low. |

The single most useful next map for this area would probably be **solar suitability by parcel and by roof**: south-facing slopes, open fields, distance to three-phase lines and to substations.
""")
