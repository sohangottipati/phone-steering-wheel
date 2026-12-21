# Code signing policy

Free code signing provided by [SignPath.io](https://about.signpath.io/), certificate by [SignPath Foundation](https://signpath.org/).

Release builds of Phone Steering Wheel (`PhoneSteeringWheel.exe` and the `PhoneSteeringWheelSetup.exe` installer) are signed. They're built by GitHub Actions from the source in this repository ([`.github/workflows/build.yml`](.github/workflows/build.yml)) when a release is published, and each signing request is approved by hand. Nothing built outside that workflow is signed.

## Team roles

- Committers and reviewers: [Sohan Gottipati](https://github.com/sohangottipati)
- Approvers: [Sohan Gottipati](https://github.com/sohangottipati)

## Privacy

Phone Steering Wheel doesn't collect or send any personal data, usage data or telemetry. The only network traffic it makes on its own:

- **Update check.** When it opens, and when you click **Check for updates**, it asks the GitHub API (`api.github.com`) for this repository's latest release. If you choose **Update now**, it downloads the installer from GitHub. GitHub's [privacy statement](https://docs.github.com/site-policy/privacy-policies/github-general-privacy-statement) applies to those requests.
- **Your phone.** It serves the steering page to devices on your own network, over HTTPS with a certificate it makes on your PC. It doesn't open ports on your router or contact any other server.

## Setting it up (maintainer notes)

1. Apply at [signpath.org](https://signpath.org/) for the open-source program. Turn on two-factor authentication for GitHub and SignPath.
2. In SignPath, install the GitHub integration (trusted build system "GitHub.com") for this repository, and create:
   - a project with slug `phone-steering-wheel`,
   - artifact configurations `app` and `installer`, from [`packaging/signpath/app.xml`](packaging/signpath/app.xml) and [`packaging/signpath/installer.xml`](packaging/signpath/installer.xml),
   - a signing policy with slug `release-signing` that uses the SignPath Foundation certificate and requires manual approval,
   - a CI user with submitter rights on that policy, and an API token for it.
3. In this repository (**Settings → Secrets and variables → Actions**): the secret `SIGNPATH_API_TOKEN` and the variable `SIGNPATH_ORGANIZATION_ID`. If you named the project or policy differently, also set the variables `SIGNPATH_PROJECT_SLUG` or `SIGNPATH_SIGNING_POLICY_SLUG`.

After that, publishing a release signs both files automatically, once the request is approved in SignPath. Until then, releases build unsigned.
