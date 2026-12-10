import pulumi
import pulumi_gcp as gcp
from environment.env_types import EnvironmentTypes

# Determine the absolute path to the 'iac' directory
import os
import sys

libs_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
# Add this directory to sys.path,
# so that we can import the iac/lib module when we run pulumi from withing the iac/auth directory
sys.path.insert(0, libs_dir)

from lib import get_resource_name, ProjectBaseConfig, get_project_base_config
from identity_platform import IdentityPlatform, NotificationConfigArgs, SendEmailArgs, DNSInfoArgs, EmailTemplateArgs
from remote_config import RemoteConfigParameters, RemoteConfigParameterArgs


def _setup_google_signin(*,
                         basic_config: ProjectBaseConfig,
                         dns_zone_name: pulumi.Output[str],
                         auth_domain: pulumi.Output[str],
                         frontend_domain: pulumi.Output[str],
                         gcp_oauth_client_id: str,
                         gcp_oauth_client_secret: str,
                         dependencies: list[pulumi.Resource]):
    """
    Setting up the Firebase custom domain is required when offering google as an identity provider.
    The user should see a custom domain (the auth_domain apex) e.g. "Sign in to continue to tabiya.tech" in the google sign in page
    instead of the default firebase domain which contains the project id
    e.g. compass-demo-xyz.firebaseapp.com.

    This function depends on the identity platform setup as it needs the firebase site to be setup first.

    :param basic_config: The basic project configuration.
    :param dns_zone_name: The DNS zone name to add the CNAME record to.
    :param auth_domain: The domain name of the auth subdomain.
    :param frontend_domain: The domain name of the frontend.
    :param dependencies: The list of resources that this function depends on.
    :return:
    """

    # Enable Google Authentication
    google_idp_cfg = gcp.identityplatform.DefaultSupportedIdpConfig(
        get_resource_name(resource="google-idp", resource_type="config"),
        client_id=gcp_oauth_client_id,
        client_secret=gcp_oauth_client_secret,
        idp_id="google.com",
        enabled=True,
        project=basic_config.project,
        opts=pulumi.ResourceOptions(depends_on=dependencies, provider=basic_config.provider),
    )

    # The issue:
    # When running `pulumi preview`, the `idp` resource does not yet exist.
    # However, `gcp.firebase.HostingSite.get(...)` tries to retrieve an existing resource immediately.
    # This causes an error during the preview phase because the Firebase Hosting Site depends on `idp`.

    # Solution:
    # - Use `apply()` to defer the call to `.get()`
    # - This ensures that the retrieval of `firebase_site` happens only after `idp` is created.
    firebase_site = pulumi.Output.all(basic_config.project, google_idp_cfg.id).apply(
        lambda args:
        # At this point the Identity Platform is already setup and the Auth domain is already verified.
        gcp.firebase.HostingSite.get(
            resource_name=get_resource_name(resource="firebase-site", resource_type="firebase-site"),
            # The default site's id is the project id. Pass the full resource name: since pulumi 3.271
            # (pulumi/pulumi#24973) the provider resolves the site from this id only, not from project/site_id below.
            id=f"projects/{args[0]}/sites/{args[0]}",
            project=args[0],
            site_id=args[0],
            opts=pulumi.ResourceOptions(provider=basic_config.provider)
        )
    )

    auth_site_rdata = firebase_site.default_url.apply(lambda s: s.replace("https://", "") + ".")
    auth_site_id = firebase_site.site_id

    # Set up the CNAME record for the auth subdomain to point to the firebase site.
    record_set = gcp.dns.RecordSet(
        get_resource_name(resource="auth", resource_type="record-set"),
        project=basic_config.project,
        # Add a dot at the end.
        name=auth_domain.apply(lambda s: s + "."),
        managed_zone=dns_zone_name,
        type="CNAME",
        ttl=300,
        rrdatas=[auth_site_rdata],
        opts=pulumi.ResourceOptions(provider=basic_config.provider)
    )

    # Set up the auth domain in firebase hosting and point it to the frontend domain.
    gcp.firebase.HostingCustomDomain(
        get_resource_name(resource="auth", resource_type="custom-domain"),
        args=gcp.firebase.HostingCustomDomainArgs(
            project=basic_config.project,
            site_id=auth_site_id,
            custom_domain=auth_domain,
            redirect_target=frontend_domain,
            wait_dns_verification=True
        ),
        opts=pulumi.ResourceOptions(provider=basic_config.provider, depends_on=dependencies + [record_set]),
    )


def _setup_email_templates_dns(basic_config: ProjectBaseConfig,
                               dns_zone_name: pulumi.Output[str],
                               domain_name: pulumi.Output[str],
                               dependencies: list[pulumi.Resource]) -> list[gcp.dns.RecordSet]:
    # Add the SPF, DKIM and firebase verification records
    # See https://firebase.google.com/docs/auth/email-custom-domain for more information and
    # https://console.firebase.google.com/project/_/authentication/emails for the setup in the firebase console.

    def _ensure_dkim_format(s: str) -> str:
        # Converts a domain name into a GCP-compatible DKIM record format
        # - Ensures subdomains with dashes (`-`) are correctly handled (`--`)
        # - Replaces dots (`.`) with dashes (`-`)
        return s.replace("-", "--").replace(".", "-")

    return [
        # Add the SPF and the firebase verification record
        gcp.dns.RecordSet(
            get_resource_name(resource="dns", resource_type="firebase-sdf-verification-record"),
            project=basic_config.project,
            name=domain_name.apply(lambda s: f"{s}."),
            managed_zone=dns_zone_name,
            type="TXT",
            ttl=300,
            rrdatas=['"v=spf1 include:_spf.firebasemail.com ~all"', basic_config.project.apply(lambda s: f'firebase={s}')],
            opts=pulumi.ResourceOptions(provider=basic_config.provider, depends_on=dependencies)
        ),

        # Add the DKIM records

        gcp.dns.RecordSet(
            get_resource_name(resource="dns", resource_type="dkim-record1"),
            project=basic_config.project,
            name=domain_name.apply(lambda s: f"firebase1._domainkey.{s}."),
            managed_zone=dns_zone_name,
            type="CNAME",
            ttl=300,
            rrdatas=[domain_name.apply(lambda s: f'mail-{_ensure_dkim_format(s)}.dkim1._domainkey.firebasemail.com.')],
            opts=pulumi.ResourceOptions(provider=basic_config.provider, depends_on=dependencies)
        ),
        gcp.dns.RecordSet(
            get_resource_name(resource="dns", resource_type="dkim-record2"),
            project=basic_config.project,
            name=domain_name.apply(lambda s: f"firebase2._domainkey.{s}."),
            managed_zone=dns_zone_name,
            type="CNAME",
            ttl=300,
            rrdatas=[domain_name.apply(lambda s: f'mail-{_ensure_dkim_format(s)}.dkim2._domainkey.firebasemail.com.')],
            opts=pulumi.ResourceOptions(provider=basic_config.provider, depends_on=dependencies)
        ),
    ]

APPS_WITH_CUSTOM_DOMAINS = [
    "njila.ai",
    "njiramoz.ai"
]


class App:
    def __init__(self, *, app_name: str, frontend_domain: pulumi.Output[str]):
        self._app_name = app_name
        self._frontend_domain = frontend_domain

    def has_custom_domain(self):
        return self._app_name.lower() in APPS_WITH_CUSTOM_DOMAINS

    def get_custom_domain_name(self):
        return self._app_name.lower()

    def get_firebase_custom_domain(self):
        if self.has_custom_domain():
            return self.get_custom_domain_name()
        else:
            return self._frontend_domain

    def get_firebase_callback_uri(self):
        if self.has_custom_domain():
            return f"https://{self.get_custom_domain_name()}/#/auth-handler"
        else:
            return self._frontend_domain.apply(lambda v: f"https://{v}/#/auth-handler")


def _setup_identity_platform(
        *,
        basic_config: ProjectBaseConfig,
        environment_type: pulumi.Output[str],
        auth_domain: pulumi.Output[str],
        frontend_domain: pulumi.Output[str],
        extra_authorized_domains: list[str],
        app_name: str,
        dependencies: list[pulumi.Resource]) -> IdentityPlatform:
    # for the development environment allow localhost
    def _get_authorized_domains(args) -> list[str]:
        _frontend_domain = args[0]
        _environment_type = args[1]
        _authorized_domains = [_frontend_domain]
        if _environment_type == EnvironmentTypes.DEV.value:
            # add more domains here depending on how the application is accessed.
            _authorized_domains.append("localhost")
        _authorized_domains.extend(extra_authorized_domains)
        return _authorized_domains

    authorized_domains = pulumi.Output.all(frontend_domain, environment_type).apply(_get_authorized_domains)
    domain_name = App(app_name=app_name, frontend_domain=frontend_domain)
    firebase_custom_domain = domain_name.get_firebase_custom_domain()
    callback_uri = domain_name.get_firebase_callback_uri()
    idp_config = IdentityPlatform(
        get_resource_name(resource="identity-platform", resource_type="default-config"),
        notification_config=NotificationConfigArgs(
            send_email=SendEmailArgs(
                # Custom email-action handler hosted by the frontend at /#/auth-handler.
                # Handles resetPassword, recoverEmail, and verifyEmail Firebase action modes.
                callback_uri=callback_uri,
                dns_info=DNSInfoArgs(
                    custom_domain=firebase_custom_domain,
                    use_custom_domain=True,
                ),
                verify_email_template=EmailTemplateArgs(
                    sender_local_part="noreply",
                    sender_display_name=app_name
                ),
                reset_password_template=EmailTemplateArgs(
                    sender_local_part="noreply",
                    sender_display_name=app_name
                )
            )
        ),
        config=gcp.identityplatform.ConfigArgs(
            authorized_domains=authorized_domains,
            mfa=gcp.identityplatform.ConfigMfaArgs(
                state="DISABLED",
            ),
            multi_tenant=gcp.identityplatform.ConfigMultiTenantArgs(
                allow_tenants=True,
            ),
            sign_in=gcp.identityplatform.ConfigSignInArgs(
                # Accounts using the same email will be linked together, Otherwise we can't see the account identifier.
                allow_duplicate_emails=False,
                anonymous=gcp.identityplatform.ConfigSignInAnonymousArgs(
                    enabled=True,
                ),
                email=gcp.identityplatform.ConfigSignInEmailArgs(
                    enabled=True,
                    password_required=True
                ),
            ),
        ),
        opts=pulumi.ResourceOptions(provider=basic_config.provider,
                                    depends_on=dependencies,
                                    delete_before_replace=True)
    )

    # If you have made changes to the idp_config, during preview,
    # you might see changes to the `identity_platform_client_api_key`, but no actual changes occurred.
    # This is because the manually created Custom IDP Config cannot track only output fields.

    # Get the api key from the client config
    api_key_value = idp_config.client.apply(lambda c: c.get("api_key"))
    pulumi.export("identity_platform_client_api_key", api_key_value)
    return idp_config


def _setup_experiments(*, basic_config: ProjectBaseConfig, app_name: str):
    """
    Set up what the frontend needs for Firebase Remote Config + A/B Testing:
    — a Firebase web app, whose app id and GA4 measurement id the frontend's Firebase config needs
    — the Remote Config parameters the experiments are attached to, with their defaults

    The experiments themselves (variants, split, goal metrics) are created in the Firebase console: there is no API.
    """
    web_app = gcp.firebase.WebApp(
        get_resource_name(resource="firebase", resource_type="web-app"),
        project=basic_config.project,
        display_name=f"{app_name} frontend",
        opts=pulumi.ResourceOptions(provider=basic_config.provider)
    )
    # The web app config read does not honour `user_project_override` alone: it bills the API call to the
    # deployer's own (root) project, where the Firebase Management API is not enabled. Bill it explicitly to the
    # environment project. A separate provider, so the resources on the shared provider are not touched.
    web_app_config_provider = gcp.Provider(
        get_resource_name(resource="firebase-web-app-config", resource_type="provider"),
        project=basic_config.project,
        billing_project=basic_config.project,
        user_project_override=True,
    )
    web_app_config = gcp.firebase.get_web_app_config_output(
        project=basic_config.project,
        web_app_id=web_app.app_id,
        opts=pulumi.InvokeOptions(provider=web_app_config_provider)
    )

    RemoteConfigParameters(
        get_resource_name(resource="remote-config", resource_type="parameters"),
        project=basic_config.project,
        parameters={
            # The Compass Lite A/B test (see frontend-new/src/experiments/compassExperience.ts)
            "compass_experience": RemoteConfigParameterArgs(
                default_value="classic",
                description="The Compass Lite A/B test arm: classic | lite"
            ),
        },
        opts=pulumi.ResourceOptions(provider=basic_config.provider)
    )

    pulumi.export("firebase_project_id", basic_config.project)
    pulumi.export("firebase_web_app_id", web_app.app_id)
    # empty until Google Analytics is linked to the Firebase project
    pulumi.export("firebase_measurement_id", web_app_config.apply(lambda c: c.measurement_id or ""))


def deploy_auth(*,
                location: str,
                environment_type: pulumi.Output[str],
                project: pulumi.Output[str],
                dns_zone_name: pulumi.Output[str],
                domain_name: pulumi.Output[str],
                auth_domain: pulumi.Output[str],
                frontend_domain: pulumi.Output[str],
                extra_authorized_domains: list[str],
                gcp_oauth_client_id: str,
                gcp_oauth_client_secret: str,
                app_name: str):
    """
    Deploy the Identity Platform for the project.

    Note: This function does not set up the "OAuth consent screen", it should be set up separately in the GCP console.
    And the auth_client_id and auth_client_secret should be passed to this function.

    — Enable Google Authentication
    — Enable Email/Password Authentication
    — Enable Anonymous Authentication

    :param app_name: The public-facing name shown in Firebase auth emails (%APP_NAME%) and
                     on the Google sign-in consent screen.  Reads from the ``auth:app_name``
                     Pulumi config key.
    """
    _basic_config = get_project_base_config(
        project=project,
        location=location,
    )

    # Set up the DNS records for sending emails from the base domain of the environment e.g. demo.compass.tabiya.tech
    record_sets = _setup_email_templates_dns(
        basic_config=_basic_config,
        dns_zone_name=dns_zone_name,
        domain_name=domain_name,
        dependencies=[]
    )

    # Set up the Google Cloud Identity Platform that provides Firebase based authentications
    idp_cfg = _setup_identity_platform(
        basic_config=_basic_config,
        environment_type=environment_type,
        auth_domain=auth_domain,
        frontend_domain=frontend_domain,
        extra_authorized_domains=extra_authorized_domains,
        app_name=app_name,
        dependencies=record_sets
    )
    _setup_google_signin(
        basic_config=_basic_config,
        dns_zone_name=dns_zone_name,
        auth_domain=auth_domain,
        frontend_domain=frontend_domain,
        gcp_oauth_client_id=gcp_oauth_client_id,
        gcp_oauth_client_secret=gcp_oauth_client_secret,
        dependencies=[idp_cfg]  # Wait for the identity platform to be setup first
    )

    _setup_experiments(basic_config=_basic_config, app_name=app_name)
