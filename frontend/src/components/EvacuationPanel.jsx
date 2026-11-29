import React from 'react';
import { Route, MapPin, X } from 'lucide-react';

function formatWhen(value) {
  if (!value) return null;
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleString();
}

export default function EvacuationPanel({ route, onClose, onClearRoute }) {
  if (!route) return null;

  const unavailable = route.status === 'unavailable'
    || route.status === 'no_destination'
    || route.routing_status === 'unavailable'
    || !route.geometry;
  const freshness = route.freshness;
  const sourceLabel = unavailable
    ? 'Routing unavailable'
    : freshness === 'stale'
      ? 'OSRM stale cache'
      : freshness === 'cached'
        ? 'OSRM cached'
        : 'OSRM road network';
  const distanceKm = Number(route.distance_meters);
  const durationMin = Number(route.duration_seconds);
  const fetchedAt = formatWhen(route.fetched_at || route.computed_at);
  const shelterFetched = formatWhen(route.shelter_fetched_at);

  return (
    <div className="bg-white border border-[#E2E8F0] rounded-[6px] p-4 text-[14px] shadow-sm flex flex-col gap-3">
      <div className="flex items-start justify-between border-b border-[#E2E8F0] pb-2">
        <div className="flex items-center gap-2">
          <Route className="w-4 h-4 text-[#09090B]" strokeWidth={1.5} />
          <span className="font-semibold text-[#0F172A] text-[14px]">Evacuation Corridor</span>
          <span className={`text-[12px] font-medium ml-1 ${unavailable ? 'text-[#B45309]' : freshness === 'stale' ? 'text-[#B45309]' : 'text-[#16A34A]'}`}>
            {sourceLabel}
          </span>
        </div>
        <button
          onClick={onClose}
          className="text-[#64748B] hover:text-[#0F172A] p-1 rounded-[4px] hover:bg-[#F1F5F9] transition"
        >
          <X className="w-4 h-4" strokeWidth={1.5} />
        </button>
      </div>

      <div className="flex flex-col gap-1 py-1">
        <div className="text-[12px] text-[#64748B]">Origin Hotspot</div>
        <div className="font-medium text-[#0F172A]">{route.zone_name || 'Not named'}</div>
        <div className="text-[12px] text-[#64748B] mt-1">Destination</div>
        <div className="font-medium text-[#09090B] flex items-center gap-1.5">
          <MapPin className="w-3.5 h-3.5 text-[#64748B]" strokeWidth={1.5} />
          {unavailable ? 'Not available' : route.shelter_name}
        </div>
        {!unavailable && route.destination_type && (
          <div className="text-[12px] text-[#64748B]">OSM type: {route.destination_type}. An officer must confirm it is a relief camp.</div>
        )}
      </div>

      {unavailable ? (
        <div className="rounded-[6px] border border-[#FDE68A] bg-[#FFFBEB] px-3 py-2 text-[12px] leading-relaxed text-[#92400E]">
          {route.message || route.why_this || 'Road-network routing is unavailable. No route was invented.'}
        </div>
      ) : (
        <div className="grid grid-cols-2 gap-4 py-2 border-t border-b border-[#E2E8F0] text-[12px]">
          <div>
            <span className="text-[#64748B]">Distance</span>
            <div className="font-medium text-[#0F172A] text-[14px] vp-mono">
              {Number.isFinite(distanceKm) ? `${(distanceKm / 1000).toFixed(1)} km` : 'Not available'}
            </div>
          </div>
          <div>
            <span className="text-[#64748B]">Driving time</span>
            <div className="font-medium text-[#0F172A] text-[14px] vp-mono">
              {Number.isFinite(durationMin) ? `${(durationMin / 60).toFixed(0)} mins` : 'Not available'}
            </div>
          </div>
        </div>
      )}

      <div className="text-[12px] text-[#64748B] leading-relaxed">
        <div>Source: {route.source || 'OSRM'}</div>
        {fetchedAt && <div>Fetched: {fetchedAt}{freshness === 'stale' ? ' (stale)' : ''}</div>}
        {route.shelter_source && (
          <div>
            Places: {route.shelter_source}
            {route.shelter_status ? ` (${route.shelter_status})` : ''}
            {shelterFetched ? ` · ${shelterFetched}` : ''}
          </div>
        )}
        {route.destination_capacity_note && (
          <div>
            {route.destination_capacity_note}
            {route.destination_capacity ? `: ${route.destination_capacity}` : ''}
          </div>
        )}
      </div>

      {(route.hazards_avoided || []).length > 0 && (
        <p className="text-[12px] text-[#166534]">Avoided: {route.hazards_avoided.join(', ')}</p>
      )}
      {(route.hazards_unavoidable || []).length > 0 && (
        <p className="text-[12px] text-[#92400E]">Unavoidable on this line: {route.hazards_unavoidable.join(', ')}</p>
      )}

      {(route.blocked_road_conflicts || []).length > 0 && (
        <div className="rounded-[6px] border border-[#F59E0B] bg-[#FFFBEB] px-3 py-2 text-[12px] leading-relaxed text-[#92400E]">
          WARNING: this route crosses {route.blocked_road_conflicts.join(', ')}; verify on the ground.
          Officer-entered blocks have no resolved status, so confirm they are still active.
        </div>
      )}

      {!unavailable && (
        <p className="text-[12px] text-[#475569] leading-relaxed">
          {route.why_this}
        </p>
      )}

      <p className="text-[12px] text-[#64748B]">Suggested corridor only. Nothing is dispatched until an officer approves it.</p>

      <button
        onClick={onClearRoute}
        className="vp-btn vp-btn-secondary w-full"
      >
        Clear Route
      </button>
    </div>
  );
}
