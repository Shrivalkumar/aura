import { Link } from "react-router";
import { EmptyState } from "../components/States";

export function NotFoundPage() {
  return (
    <EmptyState
      title="Page not found"
      description="This address does not match any section of the console."
      action={
        <Link to="/" className="text-xs text-accent hover:underline">
          Go to Command Center
        </Link>
      }
    />
  );
}
