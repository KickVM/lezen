import { requireUser } from "@/lib/auth";
import { ReadingWorkspace } from "@/components/reading-workspace";
export default async function ReadingPage() {
  await requireUser();
  return <ReadingWorkspace />;
}
