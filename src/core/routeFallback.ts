import { cityCenters } from '../themes/classic/static/cityCenters';
import { isValidPolyline } from './polyline';

type MappedActivity = {
  location_country?: string | null;
  summary_polyline?: string | null;
};

export const hasRoute = (activity: MappedActivity): boolean =>
  isValidPolyline(activity.summary_polyline);

export function keepCity(location?: string | null) {
  return location?.trimStart().startsWith('{')
    ? /["']city["']\s*:\s*["']([^"']+)["']/.exec(location)?.[1].trim()
    : undefined;
}

// A city is an approximate camera target, never a substitute GPS track.
export function cityFallback(activity: MappedActivity, zh: boolean) {
  const location = activity.location_country;
  const city = keepCity(location);
  const center = city && cityCenters.get(city);
  if (!center) return null;
  const inferred = /["']inferred["']\s*:\s*true/i.test(location ?? '');
  const label = inferred
    ? zh
      ? '推断城市'
      : 'Inferred city'
    : zh
      ? '所在城市'
      : 'City';
  return {
    center,
    message: zh
      ? `${label}：${city}，无 GPS 轨迹`
      : `${label}: ${city} · No GPS route`,
  };
}
