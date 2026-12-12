# from s4online.utils import Logger

# log = Logger(__name__)

from server_commands.clock_commands import (
    set_speed,
    toggle_pause_unpause,
)
from server_commands.interaction_commands import (
    has_choices,
    generate_choices,
    generate_phone_choices,
    select_choice,
    cancel_mixer_interaction,
    cancel_super_interaction,
    push_interaction,
)
from server_commands.lighting_commands import (
    set_color_and_intensity,
    auto_room_light_status,
    show_light_editor,
)
from server_commands.sim_commands import (
    set_active_sim,
    set_next_sim,
    skewer_icon_activated,
    request_satisfaction_reward_list,
    whims_award_prize,
)
from server_commands.ui_commands import (
    ui_dialog_respond,
    ui_dialog_pick_result,
    ui_dialog_pick_result_definiton_and_count,
    ui_dialog_pick_result_family_recipe,
    ui_dialog_text_input,
    ui_dialog_multi_picker_result,
    ui_dialog_multi_picker_selection_update,
    # ui_create_hovertip,
    toggle_silence_phone,
)
from server_commands.career_commands import (
    find_career,
    select_career,
    send_to_work,
    leave_work,
    stay_late,
)
from server_commands.inventory_commands import (
    purchase_picker_response,
    purchase_picker_response_by_ids,
    sell_picker_response_by_ids,
    sim_inventory_favorite_multiple,
    sim_inventory_sell_multiple,
    inventory_view_update,
    # create_and_add_object_to_inventory,
    # open_inventory_ui: oyunun içsel çağrısı, ağ komutu değil
)

from server_commands.outfit_commands import (
    copy_outfit,
    # set_outfit_sharing_mode,
    # switch_outfit,
    # generate_outfit,
    # show_outfit_info,
    # remove_outfit,
)
from server_commands.photo_commands import get_photo_list
from server_commands.aspiration_commands import set_primary_track

from business.business_commands import set_open_small_business
from bucks.bucks_commands import (
    request_perks_list,
    unlock_perk_by_name_or_id,
    unlock_multiple_perks_with_buck_type,
    lock_perk_by_name_or_id,
    lock_all_perks_for_bucks_type,
)
from server_commands.live_drag_commands import (
    live_drag_start,
    live_drag_end,
    live_drag_canceled,
    live_drag_sell,
)
from server_commands.travel_group_commands import (
    create_vacation,
    end_stayover,
    extend_vacation,
    end_vacation,
    show_extend_vacation,
)
from .interaction_command import (
    has_choices as custom_has_choices,
    generate_choices as custom_generate_choices,
)
from server_commands.drama_commands import (
    show_festival_info,
    show_festival_info_by_drama_node_uid,
    travel_to_event_zone,
    travel_to_event,
    cancel_scheduled_node,
)
from dynasty.dynasty_commands import (
    request_show_dynasty_configurator,
    create_dynasty,
    update_dynasty,
    set_black_sheep,
    remove_dynasty,
)
from fame.fame_commands import set_allow_fame
from family_tree.family_tree_commands import (
    family_tree_show_family_tree,
    family_tree_populate_ui,
)
from server_commands.genealogy_commands import genealogy_show_family_tree
from sims.ghost_powers.ghost_powers_commands import get_ultimate_progress
from holidays.holiday_commands import (
    get_holiday_data,
    get_active_holiday_data,
    update_holiday,
    add_holiday,
    remove_holiday,
)
from horse_competitions.horse_competition_commands import (
    show_horse_competition_ui,
    pick_new_assignee,
    start_competition,
)
from kingdom.kingdom_commands import (
    send_available_decrees,
    set_enacted_decrees,
    update_titles,
)
from server_commands.object_commands import set_object_color
from multi_unit.multi_unit_commands import (
    show_rental_unit_management,
    set_unit_rent_price,
    set_unit_signed_lease_length,
    select_tenant,
)
from notebook.notebook_commands import generate_notebook, save_notes
from social_media.social_media_commands import (
    social_media_remove_friend,
    add_social_media_reaction_to_post_ids,
    social_media_mark_posts_seen,
    social_media_mark_messages_seen,
)
from spells.spell_commands import generate_spell_book_ui
from sims.university.university_commands import enroll, cancel_enrollment_dialog
from server_commands.whim_commands import (
    refresh as whim_refresh,
    toggle_lock as whim_toggle_lock,
)
from server_commands.statistic_commands import solve_motive
from traits.trait_commands import generate_lifestyles_dialog_ui, equip_trait
from world.travel_commands import (
    get_sims_available_for_travel,
    send_travel_view_household_info,
    travel_sims_to_zone,
)
from server_commands.situation_commands import (
    show_end_situation_dialog,
    destroy_user_facing_situation,
    get_prepopulated_job_for_sims,
    get_situation_ids,
    get_situation_data,
    get_sims_for_job,
    get_valid_situation_locations,
    create_situation_with_guest_list,
    start_situation_creation,
    start_situation_creation_for_edit,
    ui_element_interacted,
)
from server_commands.ui_commands import ui_create_hovertip
from server_commands.relationship_commands import open_sim_profile_ui
from restaurants.restaurant_commands import order_for_table, refresh_configuration


from clubs.club_commands import (
    start_gathering_by_club_id,
    end_gathering_by_club_id,
    update_club,
    create_club,
    add_sim_to_club_by_id,
    request_club_invite,
    set_club_outfit_color,
    set_club_outfit_style,
    set_outfit_setting,
    request_club_building_info,
    validate_sims_against_criteria,
    remove_club_by_id,
)

COMMAND_LIST = {
    "clock.toggle_pause_unpause": toggle_pause_unpause,
    "clock.setspeed": set_speed,
    # interactions
    "interactions.phone_choices": generate_phone_choices,
    "interactions.has_choices": has_choices,
    "interactions.cancel_si": cancel_super_interaction,
    "interactions.choices": generate_choices,
    "interactions.select": select_choice,
    "interactions.cancel": cancel_mixer_interaction,
    "interactions.push": push_interaction,
    # light
    "lighting.set_color_and_intensity": set_color_and_intensity,
    "lighting.auto_room_light_status": auto_room_light_status,
    "lighting.showlighteditor": show_light_editor,
    # sim commands
    "sims.request_satisfaction_reward_list": request_satisfaction_reward_list,
    "sims.skewer_icon_activated": skewer_icon_activated,
    "sims.whims_award_prize": whims_award_prize,
    "sims.set_active": set_active_sim,
    "sims.set_next": set_next_sim,
    # ui's
    "ui.dialog.multi_picker_result": ui_dialog_multi_picker_result,
    "ui.dialog.multi_picker_selection_update": ui_dialog_multi_picker_selection_update,
    "ui.dialog.pick_result_definiton_and_count": ui_dialog_pick_result_definiton_and_count,
    "ui.dialog.pick_result_family_recipe": ui_dialog_pick_result_family_recipe,
    "ui.aspirations.set_primary": set_primary_track,
    "ui.toggle_silence_phone": toggle_silence_phone,
    "ui.dialog.pick_result": ui_dialog_pick_result,
    "ui.dialog.text_input": ui_dialog_text_input,
    "ui.dialog.respond": ui_dialog_respond,
    "ui.create_hovertip": ui_create_hovertip,
    "relationship.open_sim_profile_ui": open_sim_profile_ui,
    # restaurant
    "restaurant.order_for_table": order_for_table,
    "restaurant.refresh_configuration": refresh_configuration,
    # career
    "careers.send_to_work": send_to_work,
    "careers.find_career": find_career,
    "careers.leave_work": leave_work,
    "careers.select": select_career,
    "careers.stay_late": stay_late,
    # inventory (client → host ağ komutları: picker response'lar +
    "inventory.purchase_picker_response_by_ids": purchase_picker_response_by_ids,
    "inventory.sell_picker_response_by_ids": sell_picker_response_by_ids,
    "inventory.purchase_picker_response": purchase_picker_response,
    "inventory.sim_inventory_favorite_multiple": sim_inventory_favorite_multiple,
    "inventory.sim_inventory_sell_multiple": sim_inventory_sell_multiple,
    "inventory.view_update": inventory_view_update,
    # bucks
    "bucks.lock_all_perks_for_bucks_type": lock_all_perks_for_bucks_type,
    "bucks.unlock_multiple_perks": unlock_multiple_perks_with_buck_type,
    "bucks.request_perks_list": request_perks_list,
    "bucks.unlock_perk": unlock_perk_by_name_or_id,
    "bucks.lock_perk": lock_perk_by_name_or_id,
    # live drag
    "live_drag.canceled": live_drag_canceled,
    "live_drag.start": live_drag_start,
    "live_drag.sell": live_drag_sell,
    "live_drag.end": live_drag_end,
    # club commands
    "clubs.start_gathering_by_club_id": start_gathering_by_club_id,
    "clubs.end_gathering_by_club_id": end_gathering_by_club_id,
    "clubs.update_club": update_club,
    "clubs.create_club": create_club,
    "clubs.add_sim_to_club_by_id": add_sim_to_club_by_id,
    "clubs.request_invite": request_club_invite,
    "clubs.set_club_outfit_color": set_club_outfit_color,
    "clubs.set_club_outfit_style": set_club_outfit_style,
    "clubs.set_outfit_setting": set_outfit_setting,
    "clubs.request_club_building_info": request_club_building_info,
    "clubs.validate_sims_against_criteria": validate_sims_against_criteria,
    "clubs.remove_club_by_id": remove_club_by_id,
    # drama (festival/etkinlik)
    "drama.show_festival_info": show_festival_info,
    "drama.show_festival_info_by_drama_node_uid": show_festival_info_by_drama_node_uid,
    "drama.travel_to_event_zone": travel_to_event_zone,
    "drama.travel_to_event": travel_to_event,
    "drama.cancel_scheduled_node": cancel_scheduled_node,
    # dynasty
    "dynasty.request_show_dynasty_configurator": request_show_dynasty_configurator,
    "dynasty.create_dynasty": create_dynasty,
    "dynasty.update_dynasty": update_dynasty,
    "dynasty.set_black_sheep": set_black_sheep,
    "dynasty.remove_dynasty": remove_dynasty,
    # fame
    "fame.set_allow_fame": set_allow_fame,
    # family tree
    "family_tree.show_family_tree": family_tree_show_family_tree,
    "family_tree.populate_family_tree_ui": family_tree_populate_ui,
    "genealogy.show_family_tree": genealogy_show_family_tree,
    "ghost_powers.get_ultimate_progress": get_ultimate_progress,
    # holiday
    "holiday.get_holiday_data": get_holiday_data,
    "holiday.get_active_holiday_data": get_active_holiday_data,
    "holiday.update_holiday": update_holiday,
    "holiday.add_holiday": add_holiday,
    "holiday.remove_holiday": remove_holiday,
    # horse competition
    "horse_competition.show_ui": show_horse_competition_ui,
    "horse_competition.pick_new_assignee": pick_new_assignee,
    "horse_competition.start_competition": start_competition,
    # kingdom
    "kingdom.send_available_decrees": send_available_decrees,
    "kingdom.set_enacted_decrees": set_enacted_decrees,
    "kingdom.update_titles": update_titles,
    # multi unit (rental)
    "multi_unit.show_rental_unit_management": show_rental_unit_management,
    "multi_unit.set_unit_rent_price": set_unit_rent_price,
    "multi_unit.set_unit_signed_lease_length": set_unit_signed_lease_length,
    "multi_unit.select_tenant": select_tenant,
    # notebook
    "notebook.generate_notebook": generate_notebook,
    "notebook.save_notes": save_notes,
    "objects.set_object_color": set_object_color,
    # situations
    "situations.show_end_situation_dialog": show_end_situation_dialog,
    "situations.destroy_user_facing_situation": destroy_user_facing_situation,
    "situations.get_prepopulated_job_for_sims": get_prepopulated_job_for_sims,
    "situations.get_situation_ids": get_situation_ids,
    "situations.get_situation_data": get_situation_data,
    "situations.get_sims_for_job": get_sims_for_job,
    "situations.get_valid_situation_locations": get_valid_situation_locations,
    "situations.create_gl": create_situation_with_guest_list,
    "situations.start_situation_creation": start_situation_creation,
    "situations.start_situation_creation_for_edit": start_situation_creation_for_edit,
    "situations.ui_element_interacted": ui_element_interacted,
    # social media
    "social_media.social_media_remove_friend": social_media_remove_friend,
    "social_media.add_reaction_to_post_ids": add_social_media_reaction_to_post_ids,
    "social_media.social_media_mark_posts_seen": social_media_mark_posts_seen,
    "social_media.social_media_mark_messages_seen": social_media_mark_messages_seen,
    "spells.generate_spell_book.ui": generate_spell_book_ui,
    # university / whims
    "university.enroll": enroll,
    "university.cancel_enrollment_dialog": cancel_enrollment_dialog,
    "whims.refresh": whim_refresh,
    "whims.toggle_lock": whim_toggle_lock,
    "stats.solve_motive": solve_motive,
    # traits / lifestyles
    "lifestyles.generate_dialog.ui": generate_lifestyles_dialog_ui,
    "traits.equip_trait": equip_trait,
    # travel
    "travel.get_sims_available": get_sims_available_for_travel,
    "travel.send_travel_view_household_info": send_travel_view_household_info,
    "travel.travel_sims_to_zone": travel_sims_to_zone,
    # travels
    "travel_groups.create_vacation": create_vacation,
    "travel_groups.extend_vacation": extend_vacation,
    "travel_groups.end_stayover": end_stayover,
    "travel_groups.end_vacation": end_vacation,
    "travel_groups.show_extend_vacation": show_extend_vacation,
    # other
    "business.set_open_small_business": set_open_small_business,
    "photography.get_photo_list": get_photo_list,
    "outfits.copy_outfit": copy_outfit,
}

# ---------- Replace Lists ----------
HOST_REPLACEMENT_LIST = {
    "interactions.has_choices": custom_has_choices,
    "interactions.choices": custom_generate_choices,
}
CLIENT_REPLACEMENT_LIST = {
    "interactions.has_choices": custom_has_choices,
}

# ---------- Blocked lists ----------
CLIENT_BLOCK = [
    "clock.request_pause",
    "clock.unrequest_pause",
]
HOST_BLOCK = [
    "clock.request_pause",
    "clock.unrequest_pause",
]
