import AsyncStorage from "@react-native-async-storage/async-storage";
import { create } from "zustand";
import { createJSONStorage, persist } from "zustand/middleware";

export type PlanTier = "free" | "pro";

export const MAX_DAILY_FREE_APPLICATIONS = 2;

export interface SubscriptionState {
  plan: PlanTier;
  licenseKey: string;
  dailyApplicationCount: number;
  lastApplicationDate: string;
  setPlan: typeof setPlan;
  activatePro: typeof activatePro;
  recordApplication: () => boolean;
  canApply: () => boolean;
  canRunAutonomy: () => boolean;
  remainingToday: () => number;
}

function getTodayIsoDate(): string {
  return new Date().toISOString().split("T")[0];
}

function applicationCountForDay(state: Pick<SubscriptionState, "dailyApplicationCount" | "lastApplicationDate">, day: string): number {
  return state.lastApplicationDate === day ? state.dailyApplicationCount : 0;
}

function setPlan(plan: PlanTier): void {
  useSubscription.setState({ plan });
}

function activatePro(licenseKey: string): boolean {
  const cleaned = licenseKey.trim().toUpperCase();
  // The two exact HunterX keys are covered by the same accepted prefix.
  if (["HX-PRO-", "HUNTERX-PRO-", "PRO-"].some((prefix) => cleaned.startsWith(prefix))) {
    useSubscription.setState({ plan: "pro", licenseKey: cleaned });
    return true;
  }
  return false;
}

export const useSubscription = create<SubscriptionState>()(
  persist(
    (set, get): SubscriptionState => ({
      plan: "pro",
      licenseKey: "HUNTERX-PRO-2026",
      dailyApplicationCount: 0,
      lastApplicationDate: getTodayIsoDate(),

      setPlan,
      activatePro,

      recordApplication: () => {
        const today = getTodayIsoDate();
        const current = get();
        const count = applicationCountForDay(current, today);

        if (current.plan === "free" && count >= MAX_DAILY_FREE_APPLICATIONS) {
          return false;
        }

        set({
          dailyApplicationCount: count + 1,
          lastApplicationDate: today,
        });
        return true;
      },

      canApply: () => {
        const current = get();
        if (current.plan === "pro") return true;

        return applicationCountForDay(current, getTodayIsoDate()) < MAX_DAILY_FREE_APPLICATIONS;
      },

      canRunAutonomy: () => {
        return get().plan === "pro";
      },

      remainingToday: () => {
        const current = get();
        if (current.plan === "pro") return 9999;

        const count = applicationCountForDay(current, getTodayIsoDate());
        return Math.max(0, MAX_DAILY_FREE_APPLICATIONS - count);
      },
    }),
    {
      name: "hunterxjob-subscription-v2",
      storage: createJSONStorage(() => AsyncStorage),
    }
  )
);
