from django.contrib.admin.apps import AdminConfig


class LandolfioAdminConfig(AdminConfig):
    default_site = "website.admin_site.LandolfioAdminSite"
