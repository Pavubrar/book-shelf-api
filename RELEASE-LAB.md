# Bookshelf API • Build and release exercise

## Open the actual runs

- [215](https://dev.azure.com/Parveenkaur86/Book%20App/_build/results?buildId=215) → Test → Verify → Restore and compile the solution → MSB1009. The intentionally incorrect BookShelf.Api.sln path fails before compilation. Build was skipped. Compare the error with git ls-files '*.sln'. The filename differs in punctuation as well as case.
- [216](https://dev.azure.com/Parveenkaur86/Book%20App/_build/results?buildId=216) → Tests → three unit and five SQL integration tests. Under Artifacts check Code Coverage Report_216 and release-evidence/release.txt. Source d2a4a3dddfad34ee0c3b5222fe276d31b67b6223 produced bookshelf-api:216. Verify the registry digest before promotion.
- [217](https://dev.azure.com/Parveenkaur86/Book%20App/_build/results?buildId=217) reported an extra in-place change on job-migration. Explicit Consumption profile settings removed that difference. [218](https://dev.azure.com/Parveenkaur86/Book%20App/_build/results?buildId=218) has only Plan, with two additions. No user traffic has been switched.

## Predict the stage graph

In pipeline 15 choose the codex/api-migration-lock branch for practice. The updated YAML is on this branch. The default main branch lacks this file.

| Request | What gets compiled | Additional runtime checks |
|---|---|---|
| test (default) | Test | Offline release tests, .NET restore, build, unit and SQL integration tests, coverage. No push. |
| build | Test → Build | Test must be exactly Succeeded and the run manual. ACR push and evidence publication happen here. |
| release | Test → Build → ApproveRelease → CanaryRelease | Manual build, successful build, docker-container-testing branch, approval, protected environment. The practice branch cannot release. |
| Terraform pipeline 10, apply unchecked | Plan | No artifact publication, Review or Apply. This still authenticates and reads real state. |
| Terraform pipeline 10, apply checked | Plan → Review → Apply | Plan may publish its artifact even off main. Review and Apply require main. Apply consumes that run’s saved plan after validation. |

The template expression decides whether a stage exists at all. dependsOn supplies ordering. condition runs once the dependencies finish. Custom conditions replace the default success requirement, so keep a success check unless intentionally handling failure. In run 215 the failed Test caused Build to skip. Even a green run can contain skipped stages. Always inspect the stage graph.

## How to stop at Plan

In pipeline 10 leave Apply unchecked and confirm only Plan exists. For a new root with this template, copy the pool, terraformVersion variable and Plan job through action: plan. Remove both conditional blocks, the artifact publication and the Apply input. Do not pass a .tf filename. Set workingDirectory to the correct Terraform root. For a hard authorization boundary use a read-only planning identity with required backend permissions and protect YAML edits.

## Release prerequisites and approvals

The Terraform branch codex/api-baseline-gated pins ACR build 216 separately from the migration image. Review and merge the Terraform branch, then use a fresh approved main run for first provisioning. The API uses internal ingress. The manual curl job probes it from inside the environment. Confirm the API can resolve the Key Vault secret and reach SQL. A first revision has no previous version to receive rollback traffic.

After review, integrate the API YAML and scripts into docker-container-testing. Do not overwrite unrelated changes on that branch. Authorize pipeline 15 for terraform-dev-approval only after review. Restrict the project's broad Book-App-Connection and use scoped build/release identities before production. Set independent environment approvals and protect the release branch for enforceable separation of duties. The two YAML checks pause for human validation, but do not enforce an independent reviewer.

For a later candidate use release mode. Review the NEW build's digest before approving. Baseline verifies one stable revision and checks it privately. Canary runs the same digest for the migration, waits for success and pins the stable revision before introducing the new revision. It checks the candidate directly before setting the stable/candidate weights to 90/10. Traffic is probabilistic. Low-volume samples need not split evenly.

The protected stage waits through the second review. It rejects any observed candidate 5xx, and needs at least three 2xx requests before passing the lab metrics check. No data eventually fails closed. These are lab thresholds, not a production SLO. Check Azure Portal → Container Apps → api-migration → Monitoring → Metrics → Requests, split by revisionName and statusCodeCategory. Use Revisions and replicas to check health. Synthetic checks alone do not establish real-user reliability.

Resume only after the canary evidence looks good. Promote rechecks the candidate, requests 100% and runs a final smoke check. Rejection or failure requests baseline restoration if the baseline was captured. Check Azure after cancellation, agent loss or rollback failure. A canceled run cannot guarantee cleanup. For manual recovery, verify the previous healthy revision in the portal before using the following template. Never guess a revision name.

```bash
az containerapp ingress traffic set -g rg-migration-dev -n api-migration \
  --revision-weight "${STABLE:?Set the verified healthy revision}=100"
```

Traffic rollback leaves SQL migrations in place. Require backwards-compatible changes and a separate database recovery decision. Retain a healthy active baseline until sign-off.

## TPM handoff

Build 216 passed all eight application tests. Image and coverage evidence published. The baseline preview adds two resources and removes none. API rollout remains on hold for approval. Build engineering owns artifact traceability. Ask the API developer to confirm the health and schema compatibility checks. Agree the next update time before the release window.

## Interview drill

Explain why a green plan does not mean Apply ran. Then describe how you found MSB1009, reproduced it, fixed the exact path and verified the published digest. Finally, decide whether to promote if the health probe passes but Azure Monitor has no data.
