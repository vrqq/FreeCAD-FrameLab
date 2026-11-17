"""GUI-independent FrameLab document and geometry API."""

from .api import (create_body, create_bodies, attach_bodies, add_post_feature, add_miter, add_auto_miter_joint, add_auto_trim, move_feature,
                  remove_feature, update_feature)
from .line import create_line
from ..post_feature.auto_miter_joint import create_auto_miter_joint_controller
from .profil import create_profil, rectangle_profil, load_vendor_profil, vendor_profiles
from .vendor import link_vendor_asset, hide_unused_assets, asset_catalogue

__all__ = ["create_body", "create_bodies", "attach_bodies", "add_post_feature", "add_miter", "add_auto_miter_joint", "add_auto_trim",
           "create_line", "create_auto_miter_joint_controller", "move_feature",
           "remove_feature", "update_feature", "create_profil", "rectangle_profil",
           "load_vendor_profil", "vendor_profiles", "link_vendor_asset",
           "hide_unused_assets", "asset_catalogue"]
