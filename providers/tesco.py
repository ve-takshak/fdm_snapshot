"""Tesco Mobile (https://www.tescomobile.com/): page captures now, product journeys later."""
from .common import SiteProvider


class TescoProvider(SiteProvider):
    key = "tesco"

    menu_item_selector = "nav.main-menu-custom > ul > li"
    carousel_selector = ".cmp-carousel"
    carousel_item_selector = ".cmp-carousel__item"
    carousel_next_selector = ".cmp-carousel__action--next"
    carousel_pause_selector = ".cmp-carousel__action--pause"
    carousel_prev_selector = ".cmp-carousel__action--previous"
    carousel_active_class = "cmp-carousel__item--active"
    filter_toggle_selector = ".filter.action.secondary"
    filter_panel_selector = ".filter-holder"
    accordion_header_selector = ".cmp-accordion__button, h3[aria-expanded]"
    accordion_group_selector = ".cmp-accordion, ul"
