import { Link } from "react-router-dom";
import type { RecruitmentOrganization } from "@/api/types";
import { UserAvatar } from "@/components/common/UserAvatar";

/** Organisation émettrice : logo et nom, lien vers sa page publique. */
export function OrganizationLine({ organization, link = true }: { organization: RecruitmentOrganization; link?: boolean }) {
  const content = (
    <>
      <UserAvatar src={organization.logo} name={organization.name} size="sm" />
      <span className="truncate font-medium">{organization.name}</span>
    </>
  );
  if (!link) return <span className="inline-flex min-w-0 items-center gap-2 text-sm">{content}</span>;
  return (
    <Link to={`/organizations/${organization.id}/page`} className="inline-flex min-w-0 items-center gap-2 text-sm hover:underline">
      {content}
    </Link>
  );
}
