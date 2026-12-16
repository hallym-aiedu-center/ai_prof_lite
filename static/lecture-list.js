(() => {
    'use strict';

    document.querySelectorAll('[data-lecture-thumbnail]').forEach(thumbnail => {
        const image = thumbnail.querySelector('img');
        if (!image) return;

        const showImage = () => {
            if (image.naturalWidth > 0) {
                image.hidden = false;
                thumbnail.classList.add('is-loaded');
            }
        };
        const showFallback = () => {
            image.hidden = true;
            thumbnail.classList.remove('is-loaded');
            thumbnail.querySelector('[data-thumbnail-message]').textContent = thumbnail.dataset.errorLabel;
        };

        image.addEventListener('load', showImage);
        image.addEventListener('error', showFallback);
        if (image.complete) {
            if (image.naturalWidth > 0) showImage();
            else showFallback();
        }
    });
})();
