import { useState } from 'react';
import productImages from '../generated/product-images.json';

export default function ProductImage({ slug, alt, sizes, priority = false, className = '', onLoad, onError }) {
  const [failedSlug, setFailedSlug] = useState(null);
  const srcSet = failedSlug !== slug && Object.hasOwn(productImages, slug) ? productImages[slug] : undefined;
  const imageSizes = priority ? sizes : `auto, ${sizes}`;

  return (
    <img
      src={`/images/products/${encodeURIComponent(slug)}.jpg`}
      srcSet={srcSet}
      sizes={srcSet && imageSizes}
      alt={alt}
      width="800"
      height="800"
      loading={priority ? 'eager' : 'lazy'}
      fetchPriority={priority ? 'high' : undefined}
      decoding="async"
      onLoad={onLoad}
      onError={(event) => {
        if (srcSet) setFailedSlug(slug);
        else onError?.(event);
      }}
      className={`aspect-square bg-brand-100 object-cover ${className}`}
    />
  );
}
