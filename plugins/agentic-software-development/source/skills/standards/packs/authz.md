---
pack: authz
summary: Authorisation: one policy table, proof types, concealing denial, SQL permission filters and safe grant changes.
detect:
  - package.json :: "(casbin|oso|@casl/ability|@cerbos/[\w-]+|@openfga/sdk|@authzed/authzed-node|permitio|accesscontrol)"\s*:
  - pyproject.toml :: (^|["'\s,\[])(casbin|pycasbin|oso|cerbos|openfga-sdk|authzed|django-guardian|cedarpy)\b
  - requirements*.txt :: (?im)^\s*(casbin|pycasbin|oso|cerbos|openfga-sdk|authzed|django-guardian|cedarpy)\b
  - Cargo.toml :: (?m)^\s*(casbin|oso|cedar-policy|openfga-rs)\s*=
  - go.mod :: (github\.com/casbin/casbin|github\.com/osohq/go-oso|github\.com/openfga/go-sdk|github\.com/authzed/authzed-go|github\.com/cerbos/cerbos-sdk-go|github\.com/cedar-policy/cedar-go)
  - *.csproj :: Include="(Casbin\.NET|OpenFga\.Sdk|Cerbos\.Sdk|Authzed\.Net)[\w.]*"
  - Gemfile :: (?m)^\s*gem\s+["'](pundit|cancancan|action_policy)["']
roles: [implementer, plan, integration-test-author, reviewer:architecture, reviewer:correctness, reviewer:security]
---

# Authorisation

- **AUTHZ 1.** A check asks one question: may this principal do this verb on this resource? Call sites name the verb. They do not compare roles, creators or origins by hand.
- **AUTHZ 2.** One policy table defines, per resource kind, its scope, its verbs and the verbs each role grants. Granting an undeclared verb is a type error or a test failure.
- **AUTHZ 3.** Keep the policy logic pure and unit-tested. Load roles and grants at the boundary, then pass them to the pure check.
- **AUTHZ 4.** The boundary check returns the entity in a proof type that names the verbs it proved. A function that needs a verb takes that proof type, so an unchecked call does not compile.
- **AUTHZ 5.** A check whose result the caller discards protects only that call site. Keep the proof and pass it down to every command, service and repository mutation.
- **AUTHZ 6.** Each function takes the narrowest proof it needs. A proof of `read` does not satisfy `write`; a proof of both satisfies either.
- **AUTHZ 7.** Only the permission helpers create a proof, after the runtime check. Never accept a proof from the client. A serialised response drops the proof, and it cannot go back into a protected function.
- **AUTHZ 8.** Trusted background work (a verified webhook, a queued job, a scheduled task) uses a separate capability type with tenant provenance only. Do not weaken a request-facing function to that type; split the two entry points.
- **AUTHZ 9.** Run the permission check once, at the request boundary. Downstream functions require the proof in their types, and they do not repeat the lookup.
- **AUTHZ 10.** A resource that the principal may not see returns 404, the same response as a missing resource. Do not confirm that it exists.
- **AUTHZ 11.** An action on a resource that the principal can already see may return a typed reason, such as read-only or forbidden. The reason does not reveal details of the resource.
- **AUTHZ 12.** Every handler and server action checks the tenant and the permission itself. A check in a shared layout or shell is a UX gate only: children can render in parallel, and actions do not go through layouts.
- **AUTHZ 13.** Every repository read filters by tenant, also after a permission check. The permission layer adds to tenant isolation; it does not replace it.
- **AUTHZ 14.** A list query applies the grant filter and the state ceiling in SQL, before limit, count and pagination. Never filter a page after you fetch it, and never read grants per row.
- **AUTHZ 15.** When a request asks for several verbs, all of them must pass. Derive the eligible roles from the policy table, not from a list at the call site.
- **AUTHZ 16.** Write a rule that depends on resource state as a pure ceiling on the kind, intersected with the grants. An example is "an archived item is read-only". It is never a check at one call site.
- **AUTHZ 17.** "The creator manages it" is a grant that the creating transaction writes. It is not a rule in the check.
- **AUTHZ 18.** A resource-scoped kind gets access only from grants on that resource. Membership of the tenant does not grant access implicitly, and no admin role overrides it unless the policy table says so.
- **AUTHZ 19.** A grant to an invited person grants nothing until that person joins.
- **AUTHZ 20.** A grant or role change locks the resource and the memberships, checks the principal's permission again, then writes the grants and the audit record. All of this happens in one transaction.
- **AUTHZ 21.** Grant changes and membership removal take locks in the same order (tenant, resource, membership), so they do not deadlock or race.
- **AUTHZ 22.** A grant change cannot remove or demote the last manager of a resource. Keep this invariant in pure, tested code.
- **AUTHZ 23.** A new protected kind adds a policy-table entry and an authorised loader that returns the proof. A resource-scoped kind also adds initial grants in the creating transaction and a backfill for existing rows.
- **AUTHZ 24.** A title, label or badge derived from protected data needs the principal's read proof on the source. Test with a principal who can open the page but cannot read the source.
- **AUTHZ 25.** Every cache key for authorised data contains the tenant and the principal, or the proven permission set.
- **AUTHZ 26.** Call sites ask for a permission, never for a role. Then custom roles, inherited grants or new subject kinds can come later without changes to callers. Add a new subject kind only when a second real use exists.
