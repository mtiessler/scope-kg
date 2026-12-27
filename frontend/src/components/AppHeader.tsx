import { WarningIcon } from "@phosphor-icons/react";
import type { HealthStatus, LoadStatus } from "../types";
import { INSTITUTION } from "../lib/institution";

interface Props {
  health: HealthStatus | null;
  status: LoadStatus;
}

/**
 * Product name, plus a notice only when a backing service is down. Query
 * status lives in the results region.
 */
export default function AppHeader({ health, status }: Props) {
  return (
    <header className="border-b border-line bg-surface pt-[env(safe-area-inset-top)]">
      <div className="mx-auto flex min-h-14 max-w-[1600px] items-center justify-between gap-4 px-4 sm:px-6">
        <div className="flex min-w-0 items-center gap-3">
          <h1 className="text-[17px] font-semibold tracking-[0.06em] text-fg" translate="no">
            SCOPE
          </h1>
          <span aria-hidden="true" className="h-6 w-px shrink-0 bg-line-strong" />
          <span className="truncate text-[14px] text-fg-2" translate="no">{INSTITUTION}</span>
        </div>
        <ServiceStatus health={health} status={status} />
      </div>
    </header>
  );
}

function ServiceStatus({ health, status }: Props) {
  // Healthy or still checking: nothing to say. Only a degraded service earns header space.
  let notice: string | null = null;
  if (status === "error" || (status === "ready" && !health)) {
    notice = "Search unavailable: the SCOPE server cannot be reached";
  } else if (health && !health.neo4j && !health.opensearch) {
    notice = "Search unavailable: graph database and text search are down";
  } else if (health && !health.neo4j) {
    notice = "Search unavailable: graph database is down";
  } else if (health && !health.opensearch) {
    notice = "Text search is down; results may be incomplete";
  }

  return (
    <div role="status" className="flex min-w-0 items-start gap-2 text-[13px] font-medium text-warn">
      {notice && (
        <>
          <WarningIcon aria-hidden="true" size={16} weight="fill" className="mt-px shrink-0" />
          <span>{notice}</span>
        </>
      )}
    </div>
  );
}
