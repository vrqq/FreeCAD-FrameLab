"""GUI-independent FrameLab document and geometry API."""

from .api import (create_body, create_bodies, add_post_feature, add_miter, add_auto_miter_joint, add_auto_trim, move_feature,
                  remove_feature, update_feature)
from .line import create_line, revert_edge
from .face import create_face
from .spatial_edge import create_spatial_edge, update_spatial_edge, apply_spatial_edges
from ..post_feature.auto_miter_joint import create_auto_miter_joint_controller
from .profil import create_profil, rectangle_profil, load_vendor_profil, vendor_profiles
from .vendor import link_vendor_asset, hide_unused_assets, asset_catalogue
from .mount_geometry import mounting_plans
from .mechanics import set_material, material_dictionary, create_fem_material
from .board_geometry import board_plans
from ..post_feature.alu_board import create_alu_board, update_alu_board
from ..post_feature.alu_auto_mount import add_alu_auto_mount, update_alu_auto_mount, create_mount_body

__all__ = ["create_body", "create_bodies", "add_post_feature", "add_miter", "add_auto_miter_joint", "add_auto_trim",
           "create_line", "revert_edge", "create_face", "create_auto_miter_joint_controller", "move_feature",
           "remove_feature", "update_feature", "create_profil", "rectangle_profil",
           "load_vendor_profil", "vendor_profiles", "link_vendor_asset",
           "hide_unused_assets", "asset_catalogue"]
__all__ += ["add_alu_auto_mount", "update_alu_auto_mount", "create_mount_body", "mounting_plans"]
__all__ += ["set_material", "material_dictionary", "create_fem_material"]
__all__ += ["create_alu_board", "update_alu_board", "board_plans"]
__all__ += ["create_spatial_edge", "update_spatial_edge", "apply_spatial_edges"]
