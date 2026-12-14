import re
from pathlib import Path
import pandas as pd
import folium
import geopandas as gpd
from branca.element import Element
from branca.utilities import color_brewer
import numpy as np
from folium.plugins import HeatMap 

CAMERAS_FILE = Path("Data/Raw/alpr.geojson")
COUNTIES_FILE = Path("Data/Raw/cb_2024_us_county_500k.shp")
LPR_FILE = Path("Data/Raw/VA_LPR_DATA.csv")
TRACTS_FILE = Path("Data/processed/tracts.geojson")
OUT_MAP = Path("docs/index.html")
TRAFFIC_FILE = Path("Data/Raw/VA_TRAFFIC.csv")

AREAS = {
    "710": ("Norfolk city", 1, "Norfolk (117)"),
    "093": ("Isle of Wight County", 1, "Isle of Wight CO (046)"),
    "650": ("Hampton city", 2, "Hampton (111)"),
    "036": ("Charles City County", 2, "Charles City CO (018)"),
    "760": ("Richmond city", 3, "Richmond City (120)"),
    "087": ("Henrico County", 3, "Henrico CO (043)"),
}

def load_counties() -> gpd.GeoDataFrame:
    c = gpd.read_file(COUNTIES_FILE)
    c = c[(c["STATEFP"] == "51") & (c["COUNTYFP"].isin(AREAS))].to_crs(4326)
    c["area"] = c["COUNTYFP"].map(lambda k: AREAS[k][0])
    c["pair"] = c["COUNTYFP"].map(lambda k: AREAS[k][1])
    return c[["COUNTYFP", "area", "pair", "geometry"]]
 
 
def load_cameras(counties: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    cams = gpd.read_file(CAMERAS_FILE)
    cams = cams[cams.geometry.geom_type == "Point"].to_crs(4326)
    keep = [c for c in ["id", "operator", "surveillance:zone", "geometry"] if c in cams.columns]
    cams = cams[keep]
    return gpd.sjoin(cams, counties[["COUNTYFP", "area", "geometry"]], predicate="within").drop(
        columns="index_right"
    )
 
 
COORD_RE = re.compile(r"^\s*(-?\d+\.\d+)\s+(-?\d+\.\d+)\s*$")
 
 
def load_stops(path) -> pd.DataFrame:
    stops = pd.read_csv(path, dtype=str)
    juris_to_fips = {v[2]: k for k, v in AREAS.items()}
    stops = stops[stops["Jurisdiction"].isin(juris_to_fips)].copy()
    stops["COUNTYFP"] = stops["Jurisdiction"].map(juris_to_fips)
    xy = stops["Location"].fillna("").str.extract(COORD_RE)
    stops["lat"] = pd.to_numeric(xy[0], errors="coerce")
    stops["lon"] = pd.to_numeric(xy[1], errors="coerce")
    return stops
 
 
def area_stats(counties, cams, stops, tracts) -> pd.DataFrame:
    s = counties[["COUNTYFP", "area", "pair"]].copy()
    s["cameras"] = s["COUNTYFP"].map(cams["COUNTYFP"].value_counts()).fillna(0).astype(int)
    police = cams[cams.get("operator", pd.Series(dtype=str)).fillna("").str.contains(
        "Police|Sheriff", case=False)]
    s["police_cameras"] = s["COUNTYFP"].map(police["COUNTYFP"].value_counts()).fillna(0).astype(int)
    s["lpr_stops"] = s["COUNTYFP"].map(stops["COUNTYFP"].value_counts()).fillna(0).astype(int)
    if tracts is not None:
        pop = tracts.groupby("county")["pop_total"].sum()
        s["population"] = s["COUNTYFP"].map(pop)
        s["cams_per_10k"] = (10000 * s["cameras"] / s["population"]).round(1)
    return s.sort_values(["pair", "area"])

def add_basemaps(m):
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
        attr="Esri, Maxar, Earthstar Geographics",
        name="Satellite",
    ).add_to(m)
    folium.TileLayer(
        tiles="https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}",
        attr="Esri",
        name="Dark",
        show=False,
    ).add_to(m)
 
 
# Census tract layers: (column, layer name, color scheme, CSS gradient for the legend, shown at start)
TRACT_LAYERS = [
    ("median_income", "Median household income", "YlGnBu", "#ffffcc,#41b6c4,#253494", True),
    ("pct_black", "% Black residents", "Purples", "#f2f0f7,#9e9ac8,#54278f", False),
    ("pct_white", "% White residents", "Greens", "#edf8e9,#74c476,#006d2c", False),
    ("pct_hispanic", "% Hispanic residents", "Oranges", "#feedde,#fd8d3c,#a63603", False),
]


def add_tract_layer(m, tracts, column, name, colors, show):
    layer = folium.Choropleth(
        geo_data=tracts.__geo_interface__,
        data=tracts,
        columns=["GEOID", column],
        key_on="feature.properties.GEOID",
        fill_color=colors,
        fill_opacity=0.6,
        line_color="white",
        line_weight=0.4,
        line_opacity=0.6,
        nan_fill_color="#888888",
        nan_fill_opacity=0.3,
        name=name,
        show=show,
    )
    layer.add_to(m)
 
 
def add_legend_and_stats(m, stats, tracts=None, show_traffic=False, map_name=""):
    rows = ""
    for _, r in stats.iterrows():
        pair = f"Pair {r['pair']}" if r["pair"] else "Comparison"
        per = f" · {r['cams_per_10k']}/10k" if "cams_per_10k" in r and pd.notna(r["cams_per_10k"]) else ""
        rows += (
            f"<tr><td><b>{r['area']}</b><br><span class='muted'>{pair}</span></td>"
            f"<td style='text-align:right'>{r['cameras']}{per}<br>"
            f"<span class='muted'>{r['police_cameras']} police · {r['lpr_stops']} hit stops</span></td></tr>"
        )
 
    traffic_legend = (
        '<div class="lg-title">Traffic stop density</div>'
        '<div class="lg-bar" style="background:linear-gradient(90deg,#FCCAD5,#E65758,#C92C50,#771D32)"></div>'
        if show_traffic else ""
    )

    tract_legend = (
        '<div class="lg-title">Median household income</div>'
        '<div class="lg-bar" style="background:linear-gradient(90deg,#ffffcc,#41b6c4,#253494)"></div>'
        '<div class="lg-range"><span>lower</span><span>higher</span></div>'
    )

    html = f"""
    <style>
      .map-panel {{
        position: fixed; z-index: 1000; background: rgba(20,20,25,.88); color: #fff;
        border-radius: 8px; font: 13px/1.45 Arial, sans-serif; padding: 10px 12px;
        overflow-y: auto; box-shadow: 0 2px 8px rgba(0,0,0,.4);
      }}
      .map-panel summary {{ font-weight: bold; font-size: 15px; cursor: pointer; }}
      .map-panel[open] summary {{ margin-bottom: 6px; }}
      #stats-panel {{ top: 10px; left: 54px; width: min(300px, calc(100vw - 130px)); max-height: 45vh; }}
      #legend-panel {{ bottom: 30px; left: 10px; width: min(270px, calc(100vw - 40px)); max-height: 40vh; }}
      #stats-panel table {{ width: 100%; border-collapse: collapse; font-size: 12px; }}
      #stats-panel td {{ padding: 2px 0; vertical-align: top; }}
      .muted {{ color: #aaa; }}
      .dot {{ display: inline-block; width: 11px; height: 11px; border-radius: 50%; border: 1px solid #333; }}
      .lg-title {{ margin-top: 6px; }}
      .lg-bar {{ height: 10px; border-radius: 3px; }}
      .lg-ticks {{ display: flex; justify-content: space-between; color: #ccc; font-size: 10px; margin-top: 1px; }}
      .lg-range {{ display: flex; justify-content: space-between; color: #aaa; font-size: 11px; }}
      .leaflet-control-layers {{ max-height: 60vh; overflow-y: auto; }}
      @media (max-width: 700px) {{
        .map-panel {{ font-size: 11px; padding: 8px 10px; }}
        .map-panel summary {{ font-size: 13px; }}
        #stats-panel {{ max-height: 35vh; }}
        #legend-panel {{ max-height: 30vh; }}
        .leaflet-control-layers {{ font-size: 11px; }}
      }}
    </style>

    <details id="legend-panel" class="map-panel" open>
      <summary>Legend</summary>
      <div><span class="dot" style="background:#f5c542"></span> ALPR camera (DeFlock)</div>
      <div><span class="dot" style="background:#e74c3c"></span> Camera-hit stop (2026)</div>
      <div class="lg-title">Camera density</div>
      <div class="lg-bar" style="background:linear-gradient(90deg,#fde0c5,#f08a4b,#c0392b)"></div>
      {traffic_legend}
      {tract_legend}
      <div style="margin-top:6px"><span style="display:inline-block;width:18px;border-top:1px solid #fff"></span>
           Census tract boundary</div>
    </details>

    <details id="stats-panel" class="map-panel" open>
      <summary>Cameras by study area</summary>
      <table>{rows}</table>
      <div class="muted" style="font-size:10px; margin-top:6px">Cameras: DeFlock (crowdsourced). Income/race: ACS 2020–2024.
        Hit stops: VA Community Policing data, Jan–Sep 2026.</div>
    </details>

    <script>
      // Keep the stats panel and zoom buttons just below the color bars at the top,
      // and move them again whenever the window is resized
      function placePanels() {{
        var bottom = 0;
        document.querySelectorAll(".leaflet-top.leaflet-right .legend").forEach(function (bar) {{
          var r = bar.getBoundingClientRect();
          if (r.height > 0) bottom = Math.max(bottom, r.bottom);
        }});
        var top = bottom + 10;
        var panel = document.getElementById("stats-panel");
        if (panel) {{
          panel.style.top = top + "px";
          panel.style.maxHeight = Math.max(120, window.innerHeight - top - 220) + "px";
        }}
        var zoom = document.querySelector(".leaflet-top.leaflet-left");
        if (zoom) zoom.style.top = (top - 10) + "px";
      }}
      window.addEventListener("load", function () {{ setTimeout(placePanels, 300); }});
      window.addEventListener("resize", placePanels);
      // On small screens, start with the panels and layer list folded up
      window.addEventListener("load", function () {{
        if (window.innerWidth < 700) {{
          document.querySelectorAll(".map-panel").forEach(function (p) {{ p.removeAttribute("open"); }});
          document.querySelectorAll(".leaflet-control-layers").forEach(function (c) {{
            c.classList.remove("leaflet-control-layers-expanded");
          }});
        }}
      }});
    </script>
    """
    m.get_root().html.add_child(Element(html))

def build_map() -> folium.Map:
    counties = load_counties()
    cams = load_cameras(counties)
    stops = load_stops(LPR_FILE)
    traffic = None
    if TRAFFIC_FILE.exists():
        traffic = load_stops(TRAFFIC_FILE)
    else:
        print(f"Note: {TRAFFIC_FILE} not found — skipping the traffic stop layer")
    tracts = None
    if TRACTS_FILE.exists():
        tracts = gpd.read_file(TRACTS_FILE)
        tracts["county"] = tracts["GEOID"].str[2:5]
    else:
        print(f"Note: {TRACTS_FILE} not found — run get_tracts.py to add the income/race layers")
 
    m = folium.Map(tiles=None, attribution_control=False)  # credits live in the stats panel instead
    # Zoom so all study areas fit on screen
    minx, miny, maxx, maxy = counties.total_bounds
    m.fit_bounds([[miny, minx], [maxy, maxx]], padding=(20, 20))
    add_basemaps(m)
 
    if tracts is not None:
        for column, name, colors, _, show in TRACT_LAYERS:
            add_tract_layer(m, tracts, column, name, colors, show)
    folium.GeoJson(
        counties,
        name="Study area outlines",
        style_function=lambda _: {"color": "#ffffff", "weight": 2.5, "fillOpacity": 0, "dashArray": "6 4"},
        tooltip=folium.GeoJsonTooltip(fields=["area"], aliases=["Area"]),
    ).add_to(m)
    HeatMap(
        [[p.y, p.x] for p in cams.geometry],
        name="Camera density (heat)",
        radius=22,
        blur=18,
        min_opacity=0.25,
        gradient={0.2: "#fde0c5", 0.5: "#f08a4b", 0.8: "#e74c3c", 1.0: "#c0392b"},
    ).add_to(m)
    cam_layer = folium.FeatureGroup(name="ALPR cameras").add_to(m)
    for _, r in cams.iterrows():
        folium.CircleMarker(
            [r.geometry.y, r.geometry.x],
            radius=4.5, color="#333", weight=1, fill=True, fill_color="#f5c542", fill_opacity=0.95,
            tooltip=f"{r['area']}<br>Operator: {r.get('operator') or 'unknown'}",
        ).add_to(cam_layer)
    mapped = stops.dropna(subset=["lat", "lon"])
    stop_layer = folium.FeatureGroup(name="Camera-hit stops").add_to(m)
    for _, r in mapped.iterrows():
        folium.CircleMarker(
            [r["lat"], r["lon"]],
            radius=6, color="#fff", weight=1.5, fill=True, fill_color="#e74c3c", fill_opacity=0.95,
            tooltip=f"{r['Stop Date']}<br>{r['Race']}<br>{r['Action Taken']}",
        ).add_to(stop_layer)

    if traffic is not None:
        trafficed = traffic.dropna(subset=["lat", "lon"])
        HeatMap(
            trafficed[["lat", "lon"]].values.tolist(),
            name="Traffic stops (heat)",
            radius=22,
            blur=18,
            min_opacity=0.25,
            gradient={0.2: "#FCCAD5", 0.5: "#E65758", 0.8: "#C92C50", 1.0: "#771D32"}
        ).add_to(m)
 
    folium.LayerControl(collapsed=False).add_to(m)
 
    stats = area_stats(counties, cams, stops, tracts)
    add_legend_and_stats(m, stats, tracts=tracts, show_traffic=traffic is not None, map_name=m.get_name())
 
    print(stats.to_string(index=False))
    print(f"\n{len(cams)} cameras and {len(mapped)} of {len(stops)} hit stops drawn")
    return m
 
 
if __name__ == "__main__":
    OUT_MAP.parent.mkdir(parents=True, exist_ok=True)
    build_map().save(OUT_MAP)
    print(f"Saved {OUT_MAP} — open it in your browser")