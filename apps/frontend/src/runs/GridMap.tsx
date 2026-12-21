import { useEffect, useRef, useState } from "react";
import { divIcon, type Map as LeafletMap } from "leaflet";
import { MapContainer, Marker, Popup, TileLayer, useMap } from "react-leaflet";
import "leaflet/dist/leaflet.css";
import { describe, signs, type Grid } from "./points";

const tiles = {
  url: "https://tile.openstreetmap.org/{z}/{x}/{y}.png",
  attribution: '&copy; <a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">OpenStreetMap contributors</a>',
};

function FitGrid({ grid, reset }: { grid: Grid; reset: number }) {
  const map = useMap();
  useEffect(() => {
    function fit() {
      map.invalidateSize();
      map.fitBounds(grid.markers.map(point => [point.lat, point.lng]), { padding: [28, 44], animate: false, maxZoom: 19 });
    }
    fit();
    const observer = new ResizeObserver(fit);
    observer.observe(map.getContainer());
    return () => observer.disconnect();
  }, [map, grid, reset]);
  return null;
}

type Point = Grid["markers"][number];
type Props = { grid: Grid; keyword: string; selected: Point; select: (point: Point) => void };

export function GridMap({ grid, keyword, selected, select }: Props) {
  const [unavailable, setUnavailable] = useState(false);
  const [reset, setReset] = useState(0);
  const map = useRef<LeafletMap>(null);
  return (
    <div className="panel map-panel">
      <div className="bar">
        <h2>Карта позиций</h2>
        <div className="zoom">
          <button className="secondary" aria-label="Отдалить" onClick={() => map.current?.zoomOut()}>−</button>
          <button className="secondary" aria-label="Приблизить" onClick={() => map.current?.zoomIn()}>+</button>
          <button className="secondary" onClick={() => {
            map.current?.closePopup();
            setReset(n => n + 1);
          }}>Вся сетка</button>
        </div>
      </div>
      <MapContainer ref={map} className="grid-map" zoomControl={false} zoomSnap={0.1} scrollWheelZoom={false}
        maxZoom={19} fadeAnimation={false} zoomAnimation={false}>
        <FitGrid grid={grid} reset={reset} />
        <TileLayer {...tiles} referrerPolicy="strict-origin" maxZoom={19}
          eventHandlers={{ tileerror: () => setUnavailable(true) }} />
        {grid.markers.map(point => {
          const { tone, symbol, label } = describe(point.values.get(keyword)!);
          const active = selected.key === point.key;
          const icon = divIcon({
            className: `pin ${tone}${active ? " chosen" : ""}`,
            iconSize: [32, 32],
            html: `<span aria-hidden="true">${symbol}</span><span class="sr-only">${point.name} · ${label}</span>`,
          });
          return (
            <Marker key={point.key} position={point} icon={icon} zIndexOffset={active ? 500 : 0}
              eventHandlers={{
                popupopen: () => select(point),
                keydown: event => {
                  if (event.originalEvent.key === " ") {
                    event.originalEvent.preventDefault();
                    event.target.togglePopup();
                  }
                },
              }}>
              <Popup offset={[0, -14]} minWidth={196} maxWidth={204} autoPanPadding={[12, 38]}>
                <div className="point-card">
                  <strong>Точка {point.name}{point === grid.center && " · Центр сетки"}</strong>
                  <div>{point.lat.toFixed(5)}, {point.lng.toFixed(5)}</div>
                  <div className="point-values" tabIndex={0}>
                    {grid.phrases.map(({ keyword_id, text }) => {
                      const { tone, label } = describe(point.values.get(keyword_id)!);
                      return (
                        <div key={keyword_id} className={keyword_id === keyword ? "current" : ""}>
                          {text} <b className={`point-result ${tone}`}>{label}</b>
                        </div>
                      );
                    })}
                  </div>
                </div>
              </Popup>
            </Marker>
          );
        })}
      </MapContainer>
      {unavailable && <p className="warning" role="status">Не удалось загрузить подложку. Точки и результаты доступны.</p>}
      <div className="legend">
        <span><b className="best" />1–3</span><span><b className="good" />4–10</span><span><b className="low" />11+</span>
        {Object.values(signs).map(sign => (
          <span key={sign.symbol}><b className={sign.tone}>{sign.symbol}</b>{sign.label}</span>
        ))}
      </div>
    </div>
  );
}
