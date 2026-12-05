import { useEffect, useState } from "react";

const noReviewedCells: ReadonlySet<string> = new Set();

function readReviewed(key: string): Map<string, ReadonlySet<string>> {
  try {
    const stored: unknown = JSON.parse(localStorage.getItem(key) ?? "{}");
    if (stored && typeof stored === "object" && !Array.isArray(stored)) {
      return new Map(
        Object.entries(stored).map(([id, addresses]) => [
          id,
          new Set<string>(
            Array.isArray(addresses)
              ? addresses.filter((address) => typeof address === "string")
              : [],
          ),
        ]),
      );
    }
  } catch {
    // Keep review available when browser storage is unavailable.
  }
  return new Map();
}

export function useArtifactReview(workspaceId: string) {
  const storageKey = `folio.artifactReview.${workspaceId}`;
  const [reviews, setReviews] = useState(() => readReviewed(storageKey));

  useEffect(() => {
    if (reviews.size === 0) return;
    try {
      localStorage.setItem(
        storageKey,
        JSON.stringify(
          Object.fromEntries(
            Array.from(reviews, ([id, addresses]) => [id, [...addresses]]),
          ),
        ),
      );
    } catch {
      // State remains available in the open workspace.
    }
  }, [reviews, storageKey]);

  return {
    reviewedFor: (artifactId: string) =>
      reviews.get(artifactId) ?? noReviewedCells,
    markReviewed(artifactId: string, address: string) {
      setReviews((current) => {
        const previous = current.get(artifactId);
        if (previous?.has(address)) return current;
        const next = new Map(current);
        next.set(artifactId, new Set([...(previous ?? []), address]));
        return next;
      });
    },
  };
}

export type ArtifactReview = ReturnType<typeof useArtifactReview>;
